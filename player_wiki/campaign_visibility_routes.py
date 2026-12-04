from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Mapping, Sequence

from flask import Blueprint, Flask, abort, flash, jsonify, redirect, render_template, request, url_for

from .auth import clear_campaign_visibility_cache, get_auth_store, load_campaign_management_state
from .campaign_visibility import (
    CAMPAIGN_VISIBILITY_SCOPES,
    CAMPAIGN_VISIBILITY_SCOPE_LABELS,
    VISIBILITY_LABELS,
    VISIBILITY_PRIVATE,
    is_valid_visibility,
    list_visibility_choices,
    most_private_visibility,
    normalize_visibility_choice,
)
from .db import get_db


class CampaignVisibilityValidationError(ValueError):
    pass


class CampaignVisibilityDenied(Exception):
    pass


@dataclass(frozen=True)
class CampaignVisibilitySave:
    changed_scopes: list[str]
    defaults: dict[str, str]
    configured: dict[str, str]
    include_private: bool
    campaign: dict[str, Any] | None


def _save_campaign_visibility(
    campaign_slug: str,
    actor_user_id: int,
    values: Mapping[str, object],
    *,
    source: str,
    read_campaign_receipt: Callable[[str], dict[str, Any]] | None = None,
) -> CampaignVisibilitySave:
    connection = get_db()
    if connection.in_transaction:
        raise RuntimeError("Campaign visibility save requires its own transaction.")
    store = get_auth_store()
    with connection:
        connection.execute("BEGIN IMMEDIATE")
        state = load_campaign_management_state(campaign_slug, actor_user_id, scope="campaign")
        if state is None:
            raise CampaignVisibilityDenied("You do not have permission to manage campaign visibility.")
        actor, defaults, configured = state
        changes = {}
        for scope in CAMPAIGN_VISIBILITY_SCOPES:
            if scope not in values:
                continue
            current = configured.get(scope, defaults[scope])
            selected = normalize_visibility_choice(str(values[scope] or ""))
            if not is_valid_visibility(selected):
                label = CAMPAIGN_VISIBILITY_SCOPE_LABELS[scope]
                raise CampaignVisibilityValidationError(f"Choose a valid visibility for {label}.")
            if selected == current:
                continue
            if not actor.is_admin and VISIBILITY_PRIVATE in (current, selected):
                raise CampaignVisibilityValidationError("Only app admins can set or change Private visibility.")
            changes[scope] = selected

        for scope, visibility in changes.items():
            store.upsert_campaign_visibility_setting(
                campaign_slug, scope, visibility=visibility, updated_by_user_id=actor.id, commit=False,
            )
            store.insert_audit_event(
                event_type="campaign_visibility_updated",
                actor_user_id=actor.id,
                campaign_slug=campaign_slug,
                metadata={"scope": scope, "visibility": visibility, "source": source},
                commit=False,
            )
        saved = CampaignVisibilitySave(
            changed_scopes=[CAMPAIGN_VISIBILITY_SCOPE_LABELS[scope] for scope in changes],
            defaults=defaults,
            configured={**configured, **changes},
            include_private=actor.is_admin,
            campaign=read_campaign_receipt(campaign_slug) if read_campaign_receipt is not None else None,
        )
    clear_campaign_visibility_cache(campaign_slug)
    return saved


def campaign_control_visibility_row(
    scope: str,
    configured: str,
    default: str,
    effective: str,
    campaign_floor: str,
    *,
    include_private: bool,
) -> dict[str, Any]:
    selected = configured or default
    return {
        "scope": scope,
        "label": CAMPAIGN_VISIBILITY_SCOPE_LABELS[scope],
        "selected_visibility": selected,
        "selected_visibility_label": VISIBILITY_LABELS.get(selected, selected),
        "configured_visibility": configured,
        "configured_visibility_label": VISIBILITY_LABELS.get(configured, "") if configured else "",
        "default_visibility": default,
        "default_visibility_label": VISIBILITY_LABELS.get(default, default),
        "effective_visibility": effective,
        "effective_visibility_label": VISIBILITY_LABELS[effective],
        "choices": (
            [] if selected == VISIBILITY_PRIVATE and not include_private
            else list_visibility_choices(include_private=include_private)
        ),
        "is_overridden_by_campaign": scope != "campaign" and effective != configured and effective == campaign_floor,
    }


@dataclass(frozen=True)
class CampaignVisibilityBrowserDependencies:
    login_required: Callable[[Callable[..., Any]], Callable[..., Any]]
    load_campaign_context: Callable[[str], Any]
    can_manage_campaign_visibility: Callable[[str], bool]
    build_campaign_visibility_control_context: Callable[[str], dict[str, object]]
    get_current_user: Callable[[], Any | None]
    campaign_visibility_scopes: Sequence[str]


@dataclass(frozen=True)
class CampaignVisibilityApiDependencies:
    api_campaign_visibility_management_required: Callable[[Callable[..., Any]], Callable[..., Any]]
    get_repository: Callable[[], Any]
    get_current_user: Callable[[], Any | None]
    serialize_campaign: Callable[[Any], dict[str, Any]]
    read_campaign_receipt: Callable[[str], dict[str, Any]]
    serialize_campaign_control_visibility_row: Callable[[str, str], dict[str, Any]]
    flask_campaign_href: Callable[[str, str], str]
    load_json_object: Callable[[], dict[str, Any]]
    json_error: Callable[..., Any]
    campaign_visibility_scopes: Sequence[str]


def register_campaign_visibility_browser_routes(
    app: Flask,
    *,
    dependencies: CampaignVisibilityBrowserDependencies,
) -> None:
    def campaign_control_panel_view(campaign_slug: str):
        dependencies.load_campaign_context(campaign_slug)
        if not dependencies.can_manage_campaign_visibility(campaign_slug):
            abort(403)

        context = dependencies.build_campaign_visibility_control_context(campaign_slug)
        return render_template("campaign_control_panel.html", **context)

    def campaign_control_panel_update_visibility(campaign_slug: str):
        dependencies.load_campaign_context(campaign_slug)
        if not dependencies.can_manage_campaign_visibility(campaign_slug):
            abort(403)

        user = dependencies.get_current_user()
        if user is None:
            abort(403)

        values = {
            scope: request.form[f"{scope}_visibility"]
            for scope in dependencies.campaign_visibility_scopes
            if f"{scope}_visibility" in request.form
        }
        try:
            saved = _save_campaign_visibility(
                campaign_slug, user.id, values, source="campaign_control_panel",
            )
        except CampaignVisibilityDenied:
            abort(403)
        except CampaignVisibilityValidationError as exc:
            flash(str(exc), "error")
            return render_template(
                "campaign_control_panel.html",
                **dependencies.build_campaign_visibility_control_context(campaign_slug),
            ), 400

        if saved.changed_scopes:
            flash(f"Updated visibility for {', '.join(saved.changed_scopes)}.", "success")
        else:
            flash("Visibility settings already matched those values.", "success")
        return redirect(url_for("campaign_control_panel_view", campaign_slug=campaign_slug))

    app.add_url_rule(
        "/campaigns/<campaign_slug>/control-panel",
        endpoint="campaign_control_panel_view",
        view_func=dependencies.login_required(campaign_control_panel_view),
        methods=("GET",),
    )
    app.add_url_rule(
        "/campaigns/<campaign_slug>/control-panel/visibility",
        endpoint="campaign_control_panel_update_visibility",
        view_func=dependencies.login_required(campaign_control_panel_update_visibility),
        methods=("POST",),
    )


def register_campaign_visibility_api_routes(
    api: Blueprint,
    *,
    dependencies: CampaignVisibilityApiDependencies,
) -> None:
    def campaign_control(campaign_slug: str):
        campaign = dependencies.get_repository().get_campaign(campaign_slug)
        if campaign is None:
            abort(404)
        user = dependencies.get_current_user()
        include_private = bool(user and user.is_admin)
        return jsonify(
            {
                "ok": True,
                "campaign": dependencies.serialize_campaign(campaign),
                "visibility_rows": [
                    dependencies.serialize_campaign_control_visibility_row(campaign_slug, scope)
                    for scope in dependencies.campaign_visibility_scopes
                ],
                "can_set_private_visibility": include_private,
                "rules": [
                    {"label": "Public", "description": "Anyone can see it."},
                    {"label": "Players", "description": "Only the DM and players in the campaign can see it."},
                    {"label": "DM", "description": "Only the campaign DM can see it."},
                    {"label": "Private", "description": "Only an app admin can see it."},
                ],
                "notes": [
                    "Campaign-level visibility acts as a floor for every campaign section.",
                    "Systems also apply source-level and article-level access rules on top of the Systems scope.",
                ]
                + (
                    []
                    if include_private
                    else ["Only app admins can set or change Private visibility."]
                ),
                "links": {
                    "flask_control_url": url_for(
                        "campaign_control_panel_view",
                        campaign_slug=campaign_slug,
                    ),
                    "control_url": dependencies.flask_campaign_href(campaign_slug, "control-panel"),
                },
            }
        )

    def campaign_control_update_visibility(campaign_slug: str):
        user = dependencies.get_current_user()
        if user is None:
            return dependencies.json_error("Authentication required.", 401, code="auth_required")

        try:
            payload = dependencies.load_json_object()
        except ValueError as exc:
            return dependencies.json_error(str(exc), 400, code="validation_error")

        raw_visibility = payload.get("visibility")
        if not isinstance(raw_visibility, dict):
            return dependencies.json_error(
                "Visibility settings must be provided as an object.",
                400,
                code="validation_error",
            )

        try:
            saved = _save_campaign_visibility(
                campaign_slug, user.id, raw_visibility, source="campaign_control_api",
                read_campaign_receipt=dependencies.read_campaign_receipt,
            )
        except CampaignVisibilityDenied as exc:
            return dependencies.json_error(str(exc), 403, code="forbidden")
        except CampaignVisibilityValidationError as exc:
            return dependencies.json_error(str(exc), 400, code="validation_error")

        selected = {**saved.defaults, **saved.configured}
        campaign_floor = selected["campaign"]
        return jsonify(
            {
                "ok": True,
                "campaign": saved.campaign,
                "visibility_rows": [
                    campaign_control_visibility_row(
                        scope, saved.configured.get(scope, ""), saved.defaults[scope],
                        most_private_visibility(campaign_floor, selected[scope]), campaign_floor,
                        include_private=saved.include_private,
                    )
                    for scope in dependencies.campaign_visibility_scopes
                ],
                "changed_scopes": saved.changed_scopes,
                "message": (
                    f"Updated visibility for {', '.join(saved.changed_scopes)}."
                    if saved.changed_scopes
                    else "Visibility settings already matched those values."
                ),
            }
        )

    api.add_url_rule(
        "/campaigns/<campaign_slug>/control",
        endpoint="campaign_control",
        view_func=dependencies.api_campaign_visibility_management_required(campaign_control),
        methods=("GET",),
    )
    api.add_url_rule(
        "/campaigns/<campaign_slug>/control/visibility",
        endpoint="campaign_control_update_visibility",
        view_func=dependencies.api_campaign_visibility_management_required(
            campaign_control_update_visibility
        ),
        methods=("PATCH",),
    )
