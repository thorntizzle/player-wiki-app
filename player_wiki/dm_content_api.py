from __future__ import annotations

from typing import Any, Callable

from flask import Blueprint, abort, current_app, jsonify

from .auth import (
    can_manage_campaign_content,
    can_manage_campaign_dm_content,
    can_manage_campaign_session,
    can_manage_campaign_systems,
    get_current_user,
    get_repository,
)
from .campaign_dm_content_service import CampaignDMContentValidationError, build_statblock_parser_feedback
from .manager_content_read import manager_wiki_page_count
from ._native_read_policy import _capture_function_recipe, _function_recipe_matches


_SUMMARY_RENDERERS = tuple((name, _capture_function_recipe(globals()[name])) for name in (
    "get_repository", "can_manage_campaign_content", "can_manage_campaign_session", "can_manage_campaign_systems",
    "can_manage_campaign_dm_content", "build_statblock_parser_feedback", "jsonify",
))


def native_dm_content_summary_renderers():
    return all(_function_recipe_matches(recipe, globals().get(name)) for name, recipe in _SUMMARY_RENDERERS)


def register_dm_content_api(
    api: Blueprint,
    *,
    api_campaign_scope_access_required: Callable[..., Any],
    api_login_required: Callable[..., Any],
    json_error: Callable[..., Any],
    load_json_object: Callable[..., Any],
    serialize_campaign: Callable[..., Any],
    serialize_datetime: Callable[..., Any],
    _campaign_session_service: Callable[..., Any],
    build_dm_content_systems_payload: Callable[..., Any],
    read_content: Callable = lambda view: view,
) -> None:
    def serialize_dm_statblock(statblock) -> dict[str, Any]:
        return {
            "id": statblock.id,
            "campaign_slug": statblock.campaign_slug,
            "title": statblock.title,
            "body_markdown": statblock.body_markdown,
            "source_filename": statblock.source_filename,
            "subsection": statblock.subsection,
            "armor_class": statblock.armor_class,
            "max_hp": statblock.max_hp,
            "speed_text": statblock.speed_text,
            "movement_total": statblock.movement_total,
            "initiative_bonus": statblock.initiative_bonus,
            "parser_feedback": build_statblock_parser_feedback(statblock),
            "created_at": serialize_datetime(statblock.created_at),
            "updated_at": serialize_datetime(statblock.updated_at),
            "created_by_user_id": statblock.created_by_user_id,
            "updated_by_user_id": statblock.updated_by_user_id,
        }

    def serialize_condition_definition(definition) -> dict[str, Any]:
        return {
            "id": definition.id,
            "campaign_slug": definition.campaign_slug,
            "name": definition.name,
            "description_markdown": definition.description_markdown,
            "created_at": serialize_datetime(definition.created_at),
            "updated_at": serialize_datetime(definition.updated_at),
            "created_by_user_id": definition.created_by_user_id,
            "updated_by_user_id": definition.updated_by_user_id,
        }

    def build_dm_content_payload(campaign_slug: str) -> dict[str, Any]:
        campaign = get_repository().get_campaign(campaign_slug)
        if campaign is None:
            abort(404)

        service = current_app.extensions["campaign_dm_content_service"]
        can_manage_content = can_manage_campaign_content(campaign_slug)
        can_manage_session = can_manage_campaign_session(campaign_slug)
        can_manage_systems = can_manage_campaign_systems(campaign_slug)
        statblocks = service.list_statblocks(campaign_slug)
        conditions = service.list_condition_definitions(campaign_slug)
        session_service = _campaign_session_service()
        systems_service = current_app.extensions.get("systems_service")
        player_wiki_page_count = manager_wiki_page_count(campaign) if can_manage_content else 0
        staged_article_count = (
            session_service.count_staged_articles(campaign_slug)
            if can_manage_session and session_service is not None
            else 0
        )
        systems_lane_count = (
            systems_service.count_management_sources(campaign_slug)
            if can_manage_systems and systems_service is not None
            else 0
        )

        return {
            "campaign": serialize_campaign(campaign),
            "permissions": {
                "can_manage_dm_content": can_manage_campaign_dm_content(campaign_slug),
            },
            "statblocks": [serialize_dm_statblock(statblock) for statblock in statblocks],
            "conditions": [serialize_condition_definition(definition) for definition in conditions],
            "subpage_counts": {
                "statblocks": len(statblocks),
                "conditions": len(conditions),
                "player_wiki": player_wiki_page_count,
                "staged_articles": staged_article_count,
                "systems": systems_lane_count,
            },
        }


    @api.get("/campaigns/<campaign_slug>/dm-content")
    @read_content
    @api_campaign_scope_access_required("dm_content")
    def dm_content_state(campaign_slug: str):
        return jsonify({"ok": True, **build_dm_content_payload(campaign_slug)})

    @api.get("/campaigns/<campaign_slug>/dm-content/systems")
    @api_campaign_scope_access_required("dm_content")
    @api_login_required
    def dm_content_systems_state(campaign_slug: str):
        try:
            payload = build_dm_content_systems_payload(campaign_slug)
        except PermissionError:
            return json_error("Authentication required.", 401, code="auth_required")
        except RuntimeError as exc:
            return json_error(str(exc), 403, code="forbidden")
        return jsonify({"ok": True, **payload})

    @api.post("/campaigns/<campaign_slug>/dm-content/statblocks")
    @api_campaign_scope_access_required("dm_content")
    @api_login_required
    def dm_content_statblock_create(campaign_slug: str):
        if not can_manage_campaign_dm_content(campaign_slug):
            return json_error("You do not have permission to manage DM Content.", 403, code="forbidden")

        user = get_current_user()
        if user is None:
            return json_error("Authentication required.", 401, code="auth_required")

        try:
            payload = load_json_object()
        except ValueError as exc:
            return json_error(str(exc), 400, code="invalid_json")

        try:
            statblock = current_app.extensions["campaign_dm_content_service"].create_statblock(
                campaign_slug,
                filename=str(payload.get("filename") or "").strip(),
                data_blob=str(payload.get("markdown_text") or "").encode("utf-8"),
                subsection=str(payload.get("subsection") or "").strip(),
                created_by_user_id=user.id,
            )
        except CampaignDMContentValidationError as exc:
            return json_error(str(exc), 400, code="validation_error")

        return jsonify({"ok": True, "statblock": serialize_dm_statblock(statblock)})

    @api.put("/campaigns/<campaign_slug>/dm-content/statblocks/<int:statblock_id>")
    @api_campaign_scope_access_required("dm_content")
    @api_login_required
    def dm_content_statblock_update(campaign_slug: str, statblock_id: int):
        if not can_manage_campaign_dm_content(campaign_slug):
            return json_error("You do not have permission to manage DM Content.", 403, code="forbidden")

        user = get_current_user()
        if user is None:
            return json_error("Authentication required.", 401, code="auth_required")

        try:
            payload = load_json_object()
        except ValueError as exc:
            return json_error(str(exc), 400, code="invalid_json")

        has_markdown_text = "markdown_text" in payload
        has_body_markdown = "body_markdown" in payload
        has_subsection = "subsection" in payload
        if not has_markdown_text and not has_body_markdown and not has_subsection:
            return json_error(
                "Provide markdown_text, body_markdown, or subsection to update a statblock.",
                400,
                code="validation_error",
            )

        body_value = None
        if has_markdown_text:
            body_value = payload.get("markdown_text")
        elif has_body_markdown:
            body_value = payload.get("body_markdown")
        body_markdown = str(body_value or "") if has_markdown_text or has_body_markdown else None
        subsection = str(payload.get("subsection") or "").strip() if has_subsection else None

        try:
            statblock = current_app.extensions["campaign_dm_content_service"].update_statblock(
                campaign_slug,
                statblock_id,
                body_markdown=body_markdown,
                subsection=subsection,
                updated_by_user_id=user.id,
            )
        except CampaignDMContentValidationError as exc:
            return json_error(str(exc), 400, code="validation_error")

        return jsonify({"ok": True, "statblock": serialize_dm_statblock(statblock)})

    @api.delete("/campaigns/<campaign_slug>/dm-content/statblocks/<int:statblock_id>")
    @api_campaign_scope_access_required("dm_content")
    @api_login_required
    def dm_content_statblock_delete(campaign_slug: str, statblock_id: int):
        if not can_manage_campaign_dm_content(campaign_slug):
            return json_error("You do not have permission to manage DM Content.", 403, code="forbidden")

        try:
            statblock = current_app.extensions["campaign_dm_content_service"].delete_statblock(
                campaign_slug,
                statblock_id,
            )
        except CampaignDMContentValidationError as exc:
            return json_error(str(exc), 400, code="validation_error")

        return jsonify({"ok": True, "statblock": serialize_dm_statblock(statblock)})

    @api.post("/campaigns/<campaign_slug>/dm-content/conditions")
    @api_campaign_scope_access_required("dm_content")
    @api_login_required
    def dm_content_condition_create(campaign_slug: str):
        if not can_manage_campaign_dm_content(campaign_slug):
            return json_error("You do not have permission to manage DM Content.", 403, code="forbidden")

        user = get_current_user()
        if user is None:
            return json_error("Authentication required.", 401, code="auth_required")

        try:
            payload = load_json_object()
        except ValueError as exc:
            return json_error(str(exc), 400, code="invalid_json")

        try:
            definition = current_app.extensions["campaign_dm_content_service"].create_condition_definition(
                campaign_slug,
                name=payload.get("name", ""),
                description_markdown=payload.get("description_markdown", ""),
                created_by_user_id=user.id,
            )
        except CampaignDMContentValidationError as exc:
            return json_error(str(exc), 400, code="validation_error")

        return jsonify({"ok": True, "condition": serialize_condition_definition(definition)})

    @api.put("/campaigns/<campaign_slug>/dm-content/conditions/<int:condition_definition_id>")
    @api_campaign_scope_access_required("dm_content")
    @api_login_required
    def dm_content_condition_update(campaign_slug: str, condition_definition_id: int):
        if not can_manage_campaign_dm_content(campaign_slug):
            return json_error("You do not have permission to manage DM Content.", 403, code="forbidden")

        user = get_current_user()
        if user is None:
            return json_error("Authentication required.", 401, code="auth_required")

        try:
            payload = load_json_object()
        except ValueError as exc:
            return json_error(str(exc), 400, code="invalid_json")

        has_name = "name" in payload
        has_description = "description_markdown" in payload
        if not has_name and not has_description:
            return json_error(
                "Provide name or description_markdown to update a custom condition.",
                400,
                code="validation_error",
            )

        try:
            definition = current_app.extensions["campaign_dm_content_service"].update_condition_definition(
                campaign_slug,
                condition_definition_id,
                name=str(payload.get("name") or "") if has_name else None,
                description_markdown=(
                    str(payload.get("description_markdown") or "") if has_description else None
                ),
                updated_by_user_id=user.id,
            )
        except CampaignDMContentValidationError as exc:
            return json_error(str(exc), 400, code="validation_error")

        return jsonify({"ok": True, "condition": serialize_condition_definition(definition)})

    @api.delete("/campaigns/<campaign_slug>/dm-content/conditions/<int:condition_definition_id>")
    @api_campaign_scope_access_required("dm_content")
    @api_login_required
    def dm_content_condition_delete(campaign_slug: str, condition_definition_id: int):
        if not can_manage_campaign_dm_content(campaign_slug):
            return json_error("You do not have permission to manage DM Content.", 403, code="forbidden")

        try:
            definition = current_app.extensions["campaign_dm_content_service"].delete_condition_definition(
                campaign_slug,
                condition_definition_id,
            )
        except CampaignDMContentValidationError as exc:
            return json_error(str(exc), 400, code="validation_error")

        return jsonify({"ok": True, "condition": serialize_condition_definition(definition)})
