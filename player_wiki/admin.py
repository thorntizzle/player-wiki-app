from __future__ import annotations

import csv
import io
import json
from collections.abc import Iterator
from contextlib import ExitStack
from datetime import timedelta
from typing import Any
from uuid import uuid4

from flask import Flask, Response, abort, current_app, flash, get_flashed_messages, redirect, render_template, request, url_for
from itsdangerous import BadSignature, URLSafeSerializer

from .admin_character_assignments import (
    AccountAssignmentDenied,
    AccountAssignmentTargetMissing,
    AccountAssignmentTransferConflict,
    AccountAssignmentTransferRequired,
    AccountAssignmentValidationError,
    assignment_transfer_key,
    change_account_character_assignment,
)
from .admin_audit import (
    EVENT_TITLES,
    ActivityFilters,
    build_activity_params,
    get_activity_filters,
    list_audit_event_type_choices,
    load_dashboard_audit_context,
    load_user_audit_context,
    summarize_audit_event,
)
from .admin_context import (
    build_character_assignment_label_lookup,
    build_campaign_lookup,
    build_user_card_summaries,
    build_user_reference_payload,
    get_assignment_character_label,
    get_assignment_form_defaults,
    list_campaign_choices,
    list_character_choices,
)
from .auth import (
    admin_required,
    get_auth_store,
    get_current_user,
    get_repository,
    get_campaign_catalog,
    has_current_admin_authority,
)
from .auth_store import (
    AccountAdminTargetMissing,
    AccountAdminValidationError,
    AccountDisableConfirmationConflict,
    AccountDisableDenied,
    AccountInviteDuplicateEmail,
    AuditEventRecord,
    AuthStore,
    UserAccount,
    UserDeletionConfirmationConflict,
    matches_user_deletion_confirmation,
)
from .character_repository import CharacterRepository
from .request_lifecycle import CaptureBoundStreamResponse


_ACCOUNT_SEARCH_LIMIT = 254
_DASHBOARD_AUDIT_FILTER_KEYS = ("audit_q", "audit_event_type", "audit_campaign_slug", "audit_page")


def _dashboard_reference_params(account_query: str, activity_params: dict[str, Any]) -> dict[str, Any]:
    params = {"dashboard_return": "accounts"}
    if account_query:
        params["dashboard_account_q"] = account_query
    params.update({f"dashboard_{key}": value for key, value in activity_params.items()})
    return params


def register_admin(app: Flask) -> None:
    def get_character_repository() -> CharacterRepository:
        return current_app.extensions["character_repository"]

    def authorize_account_write(actor: UserAccount | None, store: AuthStore) -> bool:
        if not has_current_admin_authority(actor, store):
            abort(403)
        return True

    def build_local_url(path: str) -> str:
        return f"{current_app.config['BASE_URL'].rstrip('/')}{path}"

    def access_link_receipt_category(user_id: int, kind: str, receipt: str) -> str:
        return f"admin-access-link:{user_id}:{kind}:{receipt}"

    def redirect_to_access_link_receipt(user_id: int, kind: str, token: str) -> Response:
        receipt = uuid4().hex
        flash(token, access_link_receipt_category(user_id, kind, receipt))
        return redirect(url_for("admin_access_link_receipt", user_id=user_id, kind=kind, receipt=receipt), code=303)

    def build_activity_url(
        endpoint: str,
        activity_filters: dict[str, Any],
        *,
        user_id: int | None = None,
        page: int | None = None,
    ) -> str:
        params = build_activity_params(activity_filters, page=page)
        if user_id is None:
            return url_for(endpoint, **params)
        return url_for(endpoint, user_id=user_id, **params)

    def build_user_reference(
        user_id: int | None,
        display_name: str | None,
        email: str | None,
    ) -> dict[str, str] | None:
        if user_id is None:
            return None
        return build_user_reference_payload(
            user_id,
            display_name,
            email,
            href=url_for("admin_user_detail", user_id=user_id),
        )

    def audit_csv_chunks(
        events: Iterator[AuditEventRecord], campaign_lookup: dict[str, str],
    ) -> Iterator[str]:
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(
            [
                "created_at_utc",
                "event_type",
                "event_title",
                "actor_email",
                "target_email",
                "campaign_slug",
                "campaign_title",
                "character_slug",
                "details",
                "metadata_json",
            ]
        )
        yield buffer.getvalue()
        buffer.seek(0)
        buffer.truncate(0)
        for event in events:
            writer.writerow(
                [
                    event.created_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    event.event_type,
                    EVENT_TITLES.get(event.event_type, event.event_type.replace("_", " ").title()),
                    event.actor_email or "",
                    event.target_email or "",
                    event.campaign_slug or "",
                    campaign_lookup.get(event.campaign_slug or "", ""),
                    event.character_slug or "",
                    summarize_audit_event(event) or "",
                    json.dumps(event.metadata or {}, sort_keys=True),
                ]
            )
            if buffer.tell() >= 64 * 1024:
                yield buffer.getvalue()
                buffer.seek(0)
                buffer.truncate(0)
        if buffer.tell():
            yield buffer.getvalue()

    def render_audit_csv(
        *,
        filename: str,
        store: AuthStore,
        activity_filters: ActivityFilters,
        campaign_lookup: dict[str, str],
        user_id: int | None = None,
    ) -> Response:
        if request.method == "HEAD":
            response = Response(mimetype="text/csv")
            response.automatically_set_content_length = False
        else:
            with ExitStack() as resources:
                events = resources.enter_context(store.open_audit_export(
                    query=activity_filters["query"] or None,
                    event_type=activity_filters["event_type"] or None,
                    campaign_slug=activity_filters["campaign_slug"] or None,
                    actor_or_target_user_id=user_id,
                ))
                response = CaptureBoundStreamResponse(
                    audit_csv_chunks(events, campaign_lookup), resources=resources, mimetype="text/csv",
                )

        response.headers["Content-Disposition"] = f'attachment; filename="{filename}"'
        return response

    def build_dashboard_context() -> dict[str, Any]:
        store = get_auth_store()
        repository = get_campaign_catalog(get_repository)
        users = store.list_users()
        account_query = request.args.get("account_q", "").strip()[:_ACCOUNT_SEARCH_LIMIT]
        term = account_query.casefold()
        listed_users = [
            user for user in users if term in user.display_name.casefold() or term in user.email.casefold()
        ] if term else users
        account_params = {"account_q": account_query} if account_query else {}
        campaign_choices = list_campaign_choices(repository)
        campaign_lookup = build_campaign_lookup(repository)

        dashboard_audit_context = load_dashboard_audit_context(
            store,
            campaign_lookup,
            get_activity_filters(request.args, campaign_choices),
            build_page_url=lambda filters, page: url_for(
                "admin_dashboard", _anchor="admin-activity", **build_activity_params(filters, page=page), **account_params,
            ),
            build_export_url=lambda filters: build_activity_url("admin_activity_export", filters, page=1),
            build_user_reference=build_user_reference,
        )
        activity_params = build_activity_params(dashboard_audit_context["activity_filters"])

        return {
            "campaign_choices": campaign_choices,
            "audit_event_type_choices": list_audit_event_type_choices(),
            "account_query": account_query,
            "account_search_limit": _ACCOUNT_SEARCH_LIMIT,
            "account_count": len(users),
            "account_search_activity_params": activity_params,
            "dashboard_return_params": _dashboard_reference_params(account_query, activity_params),
            "clear_account_url": url_for("admin_dashboard", _anchor="admin-accounts", **activity_params),
            "clear_activity_url": url_for("admin_dashboard", _anchor="admin-activity", **account_params),
            "user_cards": build_user_card_summaries(
                store,
                listed_users,
                repository,
                get_character_repository(),
            ),
            **dashboard_audit_context,
        }

    def render_admin_dashboard(
        *,
        invite_values: dict[str, str] | None = None,
        invite_errors: dict[str, str] | None = None,
    ) -> str:
        context = build_dashboard_context()
        if invite_values is None:
            invite_values = {
                "email": "",
                "display_name": "",
                "user_type": "player" if context["campaign_choices"] else "admin",
                "campaign_slug": "",
            }
        errors = invite_errors or {}
        return render_template(
            "admin_dashboard.html", active_nav="admin", invite_form=invite_values,
            invite_errors=errors, invite_focus_field=next(iter(errors), ""), **context,
        )

    def account_disable_serializer():
        return URLSafeSerializer(current_app.secret_key, salt="admin-account-disable-v1")

    def build_user_detail_context(user: UserAccount) -> dict[str, Any]:
        store = get_auth_store()
        repository = get_campaign_catalog(get_repository)
        campaigns = list_campaign_choices(repository)
        campaign_lookup = build_campaign_lookup(repository)
        dashboard_url = url_for("admin_dashboard")
        dashboard_return_params = {}
        if request.args.get("dashboard_return") == "accounts":
            dashboard_account_query = request.args.get("dashboard_account_q", "").strip()[:_ACCOUNT_SEARCH_LIMIT]
            dashboard_activity = get_activity_filters(
                {key: request.args.get(f"dashboard_{key}") for key in _DASHBOARD_AUDIT_FILTER_KEYS},
                campaigns,
            )
            dashboard_activity_params = build_activity_params(dashboard_activity)
            dashboard_return_params = _dashboard_reference_params(dashboard_account_query, dashboard_activity_params)
            dashboard_url = url_for(
                "admin_dashboard",
                account_q=dashboard_account_query or None,
                _anchor="admin-accounts",
                **dashboard_activity_params,
            )
        memberships = store.list_memberships_for_user(
            user.id,
            statuses=("active", "invited", "removed"),
        )
        membership_by_campaign = {membership.campaign_slug: membership for membership in memberships}
        edit_campaign_slug = request.args.get("edit_membership_campaign_slug", "").strip()
        edit_membership = membership_by_campaign.get(edit_campaign_slug) if edit_campaign_slug in campaign_lookup else None
        assignments = store.list_character_assignments_for_user(user.id)
        eligible_campaigns = {
            membership.campaign_slug
            for membership in memberships
            if membership.role == "player" and membership.status == "active"
            and membership.campaign_slug in campaign_lookup
        }
        characters = get_character_repository()
        character_choices = list_character_choices(repository, characters, campaign_slugs=eligible_campaigns)
        owner_catalogs = tuple(dict.fromkeys(choice["campaign_slug"] for choice in character_choices))
        owner_names = store.list_character_assignment_owner_names(owner_catalogs)
        for choice in character_choices:
            choice["owner_name"] = owner_names.get((choice["campaign_slug"], choice["character_slug"]), "Unassigned")
        saved_only_slugs: dict[str, set[str]] = {}
        for assignment in assignments:
            if assignment.campaign_slug not in eligible_campaigns:
                saved_only_slugs.setdefault(assignment.campaign_slug, set()).add(assignment.character_slug)
        assignment_label_lookup = build_character_assignment_label_lookup(
            character_choices + list_character_choices(repository, characters, assigned_slugs=saved_only_slugs)
        )
        assignment_character_labels: dict[int, str] = {}
        saved_assignment_names: dict[str, list[str]] = {}
        for assignment in assignments:
            label = get_assignment_character_label(assignment, assignment_label_lookup)
            assignment_character_labels[assignment.id] = label
            saved_assignment_names.setdefault(assignment.campaign_slug, []).append(label)
        current_user = get_current_user()
        can_manage_account = current_user is not None and current_user.id != user.id
        disable_confirmation = ""
        if can_manage_account and user.status != "disabled":
            disable_confirmation = account_disable_serializer().dumps([
                current_user.id, user.id, user.auth_version,
            ])
        user_audit_context = load_user_audit_context(
            store,
            campaign_lookup,
            get_activity_filters(request.args, campaigns),
            user_id=user.id,
            build_page_url=lambda filters, page: url_for(
                "admin_user_detail",
                user_id=user.id,
                _anchor="admin-user-activity",
                **build_activity_params(filters, page=page),
                **dashboard_return_params,
            ),
            build_export_url=lambda filters: build_activity_url(
                "admin_user_activity_export",
                filters,
                user_id=user.id,
                page=1,
            ),
            build_user_reference=build_user_reference,
        )

        return {
            "managed_user": user,
            "campaign_choices": campaigns,
            "new_membership_campaign_choices": [
                campaign for campaign in campaigns if campaign["slug"] not in membership_by_campaign
            ],
            "edit_membership": edit_membership,
            "character_choices": character_choices,
            "assignable_character_refs": {choice["value"] for choice in character_choices},
            "assignment_eligible_campaigns": eligible_campaigns,
            "assignment_memberships_to_edit": [
                membership for membership in memberships
                if membership.campaign_slug in campaign_lookup and membership.campaign_slug not in eligible_campaigns
            ],
            "memberships": memberships,
            "membership_by_campaign": membership_by_campaign,
            "assignments": assignments,
            "assignment_character_labels": assignment_character_labels,
            "saved_assignment_names": saved_assignment_names,
            "campaign_lookup": campaign_lookup,
            "audit_event_type_choices": list_audit_event_type_choices(),
            "assignment_form_defaults": get_assignment_form_defaults(
                request.args, character_choices, default_to_first=False,
            ),
            "can_manage_account": can_manage_account,
            "disable_confirmation": disable_confirmation,
            "dashboard_url": dashboard_url,
            "dashboard_return_params": dashboard_return_params,
            **user_audit_context,
        }

    def require_user(user_id: int) -> UserAccount:
        user = get_auth_store().get_user_by_id(user_id)
        if user is None:
            abort(404)
        return user

    @app.get("/admin")
    @admin_required
    def admin_dashboard():
        return render_admin_dashboard()

    @app.get("/admin/activity/export.csv")
    @admin_required
    def admin_activity_export():
        store = get_auth_store()
        repository = get_campaign_catalog(get_repository)
        campaign_choices = list_campaign_choices(repository)
        campaign_lookup = build_campaign_lookup(repository)
        activity_filters = get_activity_filters(request.args, campaign_choices)
        return render_audit_csv(
            filename="admin-activity-export.csv",
            store=store,
            activity_filters=activity_filters,
            campaign_lookup=campaign_lookup,
        )

    @app.post("/admin/users/invite")
    @admin_required
    def admin_invite_user():
        store: AuthStore = get_auth_store()
        values = {
            field: request.form.get(field, "")
            for field in ("email", "display_name", "user_type", "campaign_slug")
        }
        email = values["email"].strip()
        display_name = values["display_name"].strip()
        requested_user_type = values["user_type"].strip().lower()
        campaign_slug = values["campaign_slug"].strip()

        # Keep the old post shape working for existing callers while the UI moves to named invite types.
        if not requested_user_type:
            legacy_is_admin = request.form.get("is_admin", "").strip()
            if legacy_is_admin == "1":
                requested_user_type = "admin"
            elif legacy_is_admin == "0":
                requested_user_type = "standard"

        values["user_type"] = requested_user_type
        values["campaign_slug"] = campaign_slug
        errors = {}
        if not email:
            errors["email"] = "Enter an email address."
        if not display_name:
            errors["display_name"] = "Enter a display name."
        if requested_user_type not in {"admin", "dm", "player", "standard"}:
            errors["user_type"] = "Choose a user type."
        elif requested_user_type in {"dm", "player"} and (
            not campaign_slug or get_repository().get_campaign(campaign_slug) is None
        ):
            errors["campaign_slug"] = "Choose a campaign for a DM or Player invite."
        if errors:
            return render_admin_dashboard(invite_values=values, invite_errors=errors), 400

        actor = get_current_user()
        try:
            user, invite_token = store.create_invited_account(
                email, display_name, is_admin=requested_user_type == "admin",
                expires_in=timedelta(hours=current_app.config["INVITE_TTL_HOURS"]),
                actor_user_id=actor.id if actor is not None else None, source="admin_screen",
                campaign_slug=campaign_slug if requested_user_type in {"dm", "player"} else None,
                campaign_role=requested_user_type if requested_user_type in {"dm", "player"} else None,
                authorize=lambda: authorize_account_write(actor, store),
            )
        except AccountInviteDuplicateEmail:
            return render_admin_dashboard(
                invite_values=values, invite_errors={"email": "An account already uses this email."},
            ), 400
        except AccountAdminValidationError as exc:
            return render_admin_dashboard(invite_values=values, invite_errors={"form": str(exc)}), 400
        return redirect_to_access_link_receipt(user.id, "invite", invite_token)

    @app.get("/admin/users/<int:user_id>")
    @admin_required
    def admin_user_detail(user_id: int):
        user = require_user(user_id)
        context = build_user_detail_context(user)
        return render_template("admin_user_detail.html", active_nav="admin", **context)

    @app.get("/admin/users/<int:user_id>/access-link/<receipt>/<any(invite,reset):kind>")
    @admin_required
    def admin_access_link_receipt(user_id: int, kind: str, receipt: str):
        user = require_user(user_id)
        if request.method == "HEAD":
            return ""
        messages = get_flashed_messages(category_filter=(access_link_receipt_category(user.id, kind, receipt),))
        link_url = None
        expires_at = None
        if messages:
            token = messages[0]
            store = get_auth_store()
            valid = store.get_valid_invite(token) if kind == "invite" else store.get_valid_password_reset(token)
            actor = get_current_user()
            if valid is not None and actor is not None:
                record, recipient = valid
                if (
                    recipient.id == user.id
                    and record.created_by_user_id == actor.id
                    and (kind != "invite" or recipient.status == "invited")
                ):
                    user = recipient
                    link_url = build_local_url(f"/{kind}/{token}")
                    expires_at = record.expires_at
        return render_template(
            "admin_access_link_receipt.html",
            active_nav="admin",
            managed_user=user,
            kind=kind,
            link_url=link_url,
            expires_at=expires_at,
        )

    @app.get("/admin/users/<int:user_id>/activity/export.csv")
    @admin_required
    def admin_user_activity_export(user_id: int):
        user = require_user(user_id)
        store = get_auth_store()
        repository = get_campaign_catalog(get_repository)
        campaign_choices = list_campaign_choices(repository)
        campaign_lookup = build_campaign_lookup(repository)
        activity_filters = get_activity_filters(request.args, campaign_choices)
        return render_audit_csv(
            filename=f"user-activity-{user.email.replace('@', '_at_')}.csv",
            store=store,
            activity_filters=activity_filters,
            user_id=user.id,
            campaign_lookup=campaign_lookup,
        )

    @app.post("/admin/users/<int:user_id>/membership")
    @admin_required
    def admin_set_membership(user_id: int):
        user = require_user(user_id)
        store = get_auth_store()
        campaign_slug = request.form.get("campaign_slug", "").strip()
        role = request.form.get("role", "").strip()
        status = request.form.get("status", "").strip()
        membership_action = request.form.get("membership_action", "").strip()

        if membership_action not in {"", "add", "edit"}:
            flash("Open Add campaign membership or edit a current membership.", "error")
            return redirect(url_for("admin_user_detail", user_id=user.id))
        campaign = get_repository().get_campaign(campaign_slug) if campaign_slug else None
        if campaign is None:
            flash("Choose a valid campaign.", "error")
            return redirect(url_for("admin_user_detail", user_id=user.id))
        if role not in {"dm", "player", "observer"}:
            flash("Choose a valid campaign role.", "error")
            return redirect(url_for("admin_user_detail", user_id=user.id))
        if status not in {"active", "invited", "removed"}:
            flash("Choose a valid membership status.", "error")
            return redirect(url_for("admin_user_detail", user_id=user.id))

        actor = get_current_user()
        try:
            membership = store.change_account_membership(
                user.id, campaign_slug, role=role, status=status, source="admin_screen",
                expected_existing={"add": False, "edit": True}.get(membership_action),
                actor_user_id=actor.id if actor is not None else None,
                authorize=lambda: authorize_account_write(actor, store),
            )
        except AccountAdminValidationError as exc:
            flash(str(exc), "error")
            return redirect(url_for("admin_user_detail", user_id=user.id))
        except AccountAdminTargetMissing:
            abort(404)
        flash(
            f"{campaign.title} membership saved as {membership.role.title()} ({membership.status.title()}).",
            "success",
        )
        return redirect(url_for("admin_user_detail", user_id=user.id))

    @app.post("/admin/users/<int:user_id>/membership/remove")
    @admin_required
    def admin_remove_membership(user_id: int):
        user = require_user(user_id)
        store = get_auth_store()
        campaign_slug = request.form.get("campaign_slug", "").strip()
        actor = get_current_user()
        try:
            membership = store.change_account_membership(
                user.id, campaign_slug, source="admin_screen",
                actor_user_id=actor.id if actor is not None else None,
                authorize=lambda: authorize_account_write(actor, store),
            )
        except AccountAdminValidationError as exc:
            flash(str(exc), "error")
            return redirect(url_for("admin_user_detail", user_id=user.id))
        except AccountAdminTargetMissing:
            abort(404)
        flash(f"Removed membership for {membership.campaign_slug}.", "success")
        return redirect(url_for("admin_user_detail", user_id=user.id))

    def transfer_serializer():
        return URLSafeSerializer(current_app.secret_key, salt="admin-character-transfer-v1")

    def render_assignment_transfer(
        user: UserAccount, campaign_slug: str, character_slug: str,
        *, review: AccountAssignmentTransferRequired | None = None, error: str = "", status: int = 200,
    ):
        actor = get_current_user()
        if actor is None:
            abort(403)
        character_ref = f"{campaign_slug}::{character_slug}"
        token = ""
        if review is not None:
            token = transfer_serializer().dumps([
                actor.id, user.id, character_ref, assignment_transfer_key(review.assignment), review.owner_name,
            ])
        return render_template(
            "admin_assignment_transfer.html",
            active_nav="admin",
            managed_user=user,
            character_ref=character_ref,
            transfer_review=review,
            transfer_token=token,
            transfer_error=error,
            assignment_url=url_for(
                "admin_user_detail", user_id=user.id, edit_assignment_campaign_slug=campaign_slug,
                edit_assignment_character_slug=character_slug, _anchor="character-assignment",
            ),
        ), status

    def change_account_assignment(
        user: UserAccount, campaign_slug: str, character_slug: str, *, remove: bool,
        reviewed_assignment: tuple[int, int, str] | None = None, previous_owner_name: str = "",
    ):
        try:
            user, character_label, campaign_title = change_account_character_assignment(
                get_auth_store(), get_character_repository(), user.id, campaign_slug, character_slug,
                remove=remove,
                load_campaign_title=lambda: build_campaign_lookup(get_repository()).get(campaign_slug, campaign_slug),
                require_transfer_review=not remove,
                reviewed_assignment=reviewed_assignment,
            )
        except AccountAssignmentDenied:
            abort(403)
        except AccountAssignmentTargetMissing:
            abort(404)
        except AccountAssignmentTransferRequired as exc:
            return render_assignment_transfer(user, campaign_slug, character_slug, review=exc)
        except AccountAssignmentTransferConflict as exc:
            return render_assignment_transfer(user, campaign_slug, character_slug, error=str(exc), status=409)
        except AccountAssignmentValidationError as exc:
            flash(str(exc), "error")
        else:
            if remove:
                flash(f"Cleared assignment for {character_label} in {campaign_title}.", "success")
            elif reviewed_assignment is not None:
                flash(
                    f"Transferred {character_label} in {campaign_title} from {previous_owner_name} to {user.display_name}.",
                    "success",
                )
            else:
                flash(f"Assigned {character_label} in {campaign_title} to {user.email}.", "success")
        return redirect(url_for("admin_user_detail", user_id=user.id))

    @app.post("/admin/users/<int:user_id>/assignment")
    @admin_required
    def admin_assign_character(user_id: int):
        user = require_user(user_id)
        raw_assignment = request.form.get("character_ref", "").strip()
        if "::" not in raw_assignment:
            flash("Choose a valid character.", "error")
            return redirect(url_for("admin_user_detail", user_id=user.id))

        campaign_slug, character_slug = raw_assignment.split("::", 1)
        token = request.form.get("transfer_review")
        if token is None:
            return change_account_assignment(user, campaign_slug, character_slug, remove=False)

        actor = get_current_user()
        if actor is None:
            abort(403)
        try:
            actor_id, recipient_id, reviewed_ref, reviewed, owner_name = transfer_serializer().loads(token)
            if (actor_id, recipient_id, reviewed_ref) != (actor.id, user.id, raw_assignment):
                raise ValueError
        except (BadSignature, TypeError, ValueError):
            return render_assignment_transfer(
                user, campaign_slug, character_slug,
                error="Review the current owner before confirming a Character transfer.", status=400,
            )
        return change_account_assignment(
            user, campaign_slug, character_slug, remove=False,
            reviewed_assignment=tuple(reviewed), previous_owner_name=owner_name,
        )

    @app.post("/admin/users/<int:user_id>/assignment/remove")
    @admin_required
    def admin_remove_character_assignment(user_id: int):
        user = require_user(user_id)
        campaign_slug = request.form.get("campaign_slug", "").strip()
        character_slug = request.form.get("character_slug", "").strip()
        return change_account_assignment(user, campaign_slug, character_slug, remove=True)

    @app.post("/admin/users/<int:user_id>/invite")
    @admin_required
    def admin_issue_invite(user_id: int):
        user = require_user(user_id)
        if user.status != "invited":
            flash("Invite links are only available for invited users.", "error")
            return redirect(url_for("admin_user_detail", user_id=user.id))

        actor = get_current_user()
        store = get_auth_store()
        try:
            invite_token = store.issue_account_access_link(
                user.id, invite=True, expires_in=timedelta(hours=current_app.config["INVITE_TTL_HOURS"]),
                actor_user_id=actor.id if actor is not None else None, source="admin_screen",
                authorize=lambda: authorize_account_write(actor, store),
            )
        except AccountAdminValidationError as exc:
            flash(str(exc), "error")
            return redirect(url_for("admin_user_detail", user_id=user.id))
        except AccountAdminTargetMissing:
            abort(404)
        return redirect_to_access_link_receipt(user.id, "invite", invite_token)

    @app.post("/admin/users/<int:user_id>/password-reset")
    @admin_required
    def admin_issue_password_reset(user_id: int):
        user = require_user(user_id)
        if not user.is_active:
            flash("Password resets are only available for active users.", "error")
            return redirect(url_for("admin_user_detail", user_id=user.id))

        actor = get_current_user()
        store = get_auth_store()
        try:
            reset_token = store.issue_account_access_link(
                user.id, invite=False, expires_in=timedelta(hours=current_app.config["RESET_TTL_HOURS"]),
                actor_user_id=actor.id if actor is not None else None, source="admin_screen",
                authorize=lambda: authorize_account_write(actor, store),
            )
        except AccountAdminValidationError as exc:
            flash(str(exc), "error")
            return redirect(url_for("admin_user_detail", user_id=user.id))
        except AccountAdminTargetMissing:
            abort(404)
        return redirect_to_access_link_receipt(user.id, "reset", reset_token)

    @app.post("/admin/users/<int:user_id>/disable")
    @admin_required
    def admin_disable_user(user_id: int):
        user = require_user(user_id)
        actor = get_current_user()
        if actor is None:
            abort(403)
        account_actions_url = url_for("admin_user_detail", user_id=user.id, _anchor="account-actions")
        if actor.id == user.id:
            flash("The admin screen will not disable the account you are currently using.", "error")
            return redirect(account_actions_url)
        if request.form.get("cancel_confirmation") == "1":
            return redirect(account_actions_url)

        try:
            actor_id, target_id, reviewed_auth_version = account_disable_serializer().loads(
                request.form.get("disable_confirmation", ""),
            )
            if (actor_id, target_id) != (actor.id, user.id) or type(reviewed_auth_version) is not int:
                raise ValueError
        except (BadSignature, TypeError, ValueError):
            flash("Open Disable user and confirm the account before continuing.", "error")
            return redirect(account_actions_url)

        store = get_auth_store()
        try:
            updated_user = store.disable_user(
                user.id, actor_user_id=actor.id, source="admin_screen",
                authorize=lambda: has_current_admin_authority(actor, store),
                reviewed_auth_version=reviewed_auth_version,
            )
        except AccountDisableDenied:
            abort(403)
        except AccountDisableConfirmationConflict:
            flash("The account changed. Review its current status before confirming.", "error")
            return redirect(account_actions_url)
        if updated_user is None:
            abort(404)
        flash(f"{updated_user.display_name} is disabled. Sign-in is blocked until you re-enable the account.", "success")
        return redirect(account_actions_url)

    @app.post("/admin/users/<int:user_id>/enable")
    @admin_required
    def admin_enable_user(user_id: int):
        user = require_user(user_id)
        if user.status != "disabled":
            flash("Only disabled users can be re-enabled.", "error")
            return redirect(url_for("admin_user_detail", user_id=user.id))

        actor = get_current_user()
        if actor is not None and actor.id == user.id:
            flash("The admin screen will not re-enable the account you are currently using.", "error")
            return redirect(url_for("admin_user_detail", user_id=user.id))

        store = get_auth_store()
        try:
            enabled_user = store.reenable_account(
                user.id, actor_user_id=actor.id if actor is not None else None, source="admin_screen",
                authorize=lambda: authorize_account_write(actor, store),
            )
        except AccountAdminValidationError as exc:
            flash(str(exc), "error")
            return redirect(url_for("admin_user_detail", user_id=user.id))
        except AccountAdminTargetMissing:
            abort(404)
        if enabled_user.status == "active":
            flash(f"Re-enabled user {enabled_user.email}.", "success")
        else:
            flash(
                f"Re-enabled user {enabled_user.email}. The account is back in invited status.",
                "success",
            )
        return redirect(url_for("admin_user_detail", user_id=enabled_user.id))

    @app.post("/admin/users/<int:user_id>/delete")
    @admin_required
    def admin_delete_user(user_id: int):
        user = require_user(user_id)
        actor = get_current_user()
        if actor is not None and actor.id == user.id:
            flash("The admin screen will not delete the account you are currently using.", "error")
            return redirect(url_for("admin_user_detail", user_id=user.id))

        confirm_account = request.form.get("confirm_account", "")
        if not matches_user_deletion_confirmation(user, confirm_account=confirm_account):
            context = build_user_detail_context(user)
            return render_template(
                "admin_user_detail.html",
                active_nav="admin",
                delete_error=f"Type DELETE USER {user.id} exactly to confirm deletion.",
                **context,
            ), 400

        store = get_auth_store()
        actor_user_id = actor.id if actor is not None else None
        try:
            deleted_user = store.delete_user(
                user.id, confirm_account=confirm_account, actor_user_id=actor_user_id, source="admin_screen",
                authorize=lambda: authorize_account_write(actor, store),
            )
        except UserDeletionConfirmationConflict:
            current_user = require_user(user.id)
            context = build_user_detail_context(current_user)
            return render_template(
                "admin_user_detail.html",
                active_nav="admin",
                delete_error="The account changed. Review it and type the confirmation again.",
                **context,
            ), 409
        if deleted_user is None:
            abort(404)

        if deleted_user.retired_at is not None:
            flash("Account deleted. Historical attribution is anonymous.", "success")
        else:
            flash(f"Deleted user {deleted_user.email}.", "success")
        return redirect(url_for("admin_dashboard"))
