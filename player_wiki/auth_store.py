from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
from collections import defaultdict
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Iterator

from .db import get_db, open_readonly_request_database
from .runtime_security import sanitize_audit_metadata
from .themes import DEFAULT_THEME_KEY, normalize_theme_key


def serialize_audit_metadata(metadata: dict[str, Any], *, event_type: str) -> str:
    """Choose native audit whitespace only; callers retain all admission checks."""
    proof = metadata.get("native_requalification") if type(metadata) is dict else None
    native = (
        event_type == "character_update_applied"
        and type(metadata) is dict
        and metadata.get("source") == "character_source_repair"
        and metadata.get("manager_action") == "native_requalify"
        and metadata.get("review_action") == "native_requalify"
        and type(proof) is dict
        and type(proof.get("schema_version")) is int
        and proof["schema_version"] in {1, 2, 3, 4, 5, 6, 7, 8}
    )
    if native:
        return json.dumps(metadata, sort_keys=True, separators=(",", ":"), allow_nan=False)
    # Other audit readers include spacing-sensitive queries. Preserve their bytes.
    return json.dumps(metadata, sort_keys=True)

SESSION_CHAT_ORDER_NEWEST_FIRST = "newest_first"
SESSION_CHAT_ORDER_OLDEST_FIRST = "oldest_first"
DEFAULT_SESSION_CHAT_ORDER = SESSION_CHAT_ORDER_NEWEST_FIRST
FRONTEND_MODE_FLASK = "flask"
DEFAULT_FRONTEND_MODE = FRONTEND_MODE_FLASK
SESSION_CHAT_ORDER_LABELS = {
    SESSION_CHAT_ORDER_NEWEST_FIRST: "Newest first",
    SESSION_CHAT_ORDER_OLDEST_FIRST: "Oldest first",
}
SESSION_CHAT_ORDER_CHOICES = [
    {
        "value": SESSION_CHAT_ORDER_NEWEST_FIRST,
        "label": SESSION_CHAT_ORDER_LABELS[SESSION_CHAT_ORDER_NEWEST_FIRST],
        "description": "Show new messages and revealed articles above older entries in the live Session chat window.",
    },
    {
        "value": SESSION_CHAT_ORDER_OLDEST_FIRST,
        "label": SESSION_CHAT_ORDER_LABELS[SESSION_CHAT_ORDER_OLDEST_FIRST],
        "description": "Keep the live Session chat window in chronological order from top to bottom.",
    },
]
VALID_SESSION_CHAT_ORDERS = frozenset(
    {
        SESSION_CHAT_ORDER_NEWEST_FIRST,
        SESSION_CHAT_ORDER_OLDEST_FIRST,
    }
)
VALID_FRONTEND_MODES = frozenset({FRONTEND_MODE_FLASK})
_RETIRED_ACCOUNT_LABEL = "Deleted account"
_ACCOUNT_ACCESS_TABLES = (
    "campaign_memberships", "character_assignments", "user_preferences",
    "invite_tokens", "password_reset_tokens", "sessions", "api_tokens",
)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def isoformat(value: datetime) -> str:
    return value.astimezone(timezone.utc).replace(microsecond=0).isoformat()


def parse_timestamp(value: str | None) -> datetime | None:
    if not value:
        return None

    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def normalize_email(value: str) -> str:
    return value.strip().lower()


def hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def generate_token() -> str:
    return secrets.token_urlsafe(32)


def normalize_session_chat_order(value: str | None) -> str:
    normalized = str(value or "").strip().lower()
    if normalized in VALID_SESSION_CHAT_ORDERS:
        return normalized
    return DEFAULT_SESSION_CHAT_ORDER


def is_valid_session_chat_order(value: str | None) -> bool:
    return str(value or "").strip().lower() in VALID_SESSION_CHAT_ORDERS


def normalize_frontend_mode(value: str | None) -> str:
    normalized = str(value or "").strip().lower()
    if normalized in VALID_FRONTEND_MODES:
        return normalized
    return DEFAULT_FRONTEND_MODE


@dataclass(slots=True)
class UserAccount:
    id: int
    email: str
    display_name: str
    is_admin: bool
    status: str
    password_hash: str | None
    auth_version: int
    created_at: datetime
    updated_at: datetime
    retired_at: datetime | None = None

    @property
    def is_active(self) -> bool:
        return self.status == "active"


class AccountDisableDenied(Exception):
    """The originating Admin authority changed before the account write."""


class AccountDisableConfirmationConflict(Exception):
    """The reviewed account state changed before disable."""


class AccountAdminValidationError(ValueError):
    """The requested account operation no longer matches its current state."""


class AccountInviteDuplicateEmail(AccountAdminValidationError):
    """An invitation would reuse an existing account email."""


class AccountAdminTargetMissing(LookupError):
    """The target account is no longer present."""


class AccountAdminDenied(Exception):
    """The current credential no longer has app-admin authority."""


class CredentialIssueConflict(Exception):
    """The account changed before its verified credential could be issued."""


class UserDeletionConfirmationConflict(Exception):
    """The deletion confirmation no longer matches the locked account."""


def matches_user_deletion_confirmation(
    user: UserAccount,
    *,
    confirm_account: str | None = None,
    confirm_email: str | None = None,
) -> bool:
    if confirm_account == f"DELETE USER {user.id}":
        return True
    submitted_email = (confirm_email or "").strip()
    return bool(user.email.strip() and submitted_email) and submitted_email.lower() == user.email.lower()


@dataclass(slots=True)
class CampaignMembership:
    id: int
    user_id: int
    campaign_slug: str
    role: str
    status: str
    created_at: datetime
    updated_at: datetime


@dataclass(slots=True)
class UserPreferences:
    user_id: int
    theme_key: str
    session_chat_order: str
    frontend_mode: str
    updated_at: datetime


@dataclass(slots=True)
class CampaignVisibilitySetting:
    campaign_slug: str
    scope: str
    visibility: str
    updated_at: datetime
    updated_by_user_id: int | None


@dataclass(slots=True)
class CharacterAssignment:
    id: int
    user_id: int
    campaign_slug: str
    character_slug: str
    assignment_type: str
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class SessionReadinessAssignmentSummary:
    valid_assignment_count: int = 0
    has_dangling_assignments: bool = False


@dataclass(slots=True)
class InviteTokenRecord:
    id: int
    user_id: int
    expires_at: datetime
    used_at: datetime | None
    created_by_user_id: int | None
    created_at: datetime


@dataclass(slots=True)
class PasswordResetTokenRecord:
    id: int
    user_id: int
    expires_at: datetime
    used_at: datetime | None
    created_by_user_id: int | None
    created_at: datetime


@dataclass(slots=True)
class SessionRecord:
    id: int
    user_id: int
    created_at: datetime
    last_seen_at: datetime
    expires_at: datetime
    revoked_at: datetime | None
    user_agent: str | None
    ip_address: str | None


@dataclass(slots=True)
class ApiTokenRecord:
    id: int
    user_id: int
    label: str
    created_at: datetime
    last_used_at: datetime
    expires_at: datetime | None
    revoked_at: datetime | None
    created_by_user_id: int | None

    @property
    def is_active(self) -> bool:
        if self.revoked_at is not None:
            return False
        if self.expires_at is not None and self.expires_at <= utcnow():
            return False
        return True


@dataclass(slots=True)
class AuditEventRecord:
    id: int
    actor_user_id: int | None
    target_user_id: int | None
    campaign_slug: str | None
    character_slug: str | None
    event_type: str
    metadata: dict[str, Any]
    created_at: datetime
    actor_display_name: str | None
    actor_email: str | None
    target_display_name: str | None
    target_email: str | None


class AuthStore:
    def create_user(
        self,
        email: str,
        display_name: str,
        *,
        is_admin: bool = False,
        status: str = "invited",
        password_hash: str | None = None,
        commit: bool = True,
    ) -> UserAccount:
        normalized_email = normalize_email(email)
        now = isoformat(utcnow())
        connection = get_db()
        cursor = connection.execute(
            """
            INSERT INTO users (
                email,
                display_name,
                is_admin,
                status,
                password_hash,
                auth_version,
                created_at,
                updated_at
            )
            VALUES (?, ?, ?, ?, ?, 1, ?, ?)
            """,
            (
                normalized_email,
                display_name.strip(),
                int(is_admin),
                status,
                password_hash,
                now,
                now,
            ),
        )
        if commit:
            connection.commit()
        return self.get_user_by_id(int(cursor.lastrowid))

    def get_user_by_email(self, email: str, *, connection=None) -> UserAccount | None:
        connection = get_db() if connection is None else connection
        row = connection.execute(
            "SELECT * FROM users WHERE email = ? AND retired_at IS NULL",
            (normalize_email(email),),
        ).fetchone()
        return self._map_user(row)

    def get_user_by_id(self, user_id: int) -> UserAccount | None:
        row = get_db().execute("SELECT * FROM users WHERE id = ? AND retired_at IS NULL", (user_id,)).fetchone()
        return self._map_user(row)

    def get_user_display_name_for_history(self, user_id: int) -> str | None:
        row = get_db().execute("SELECT display_name FROM users WHERE id = ?", (user_id,)).fetchone()
        return str(row["display_name"]) if row is not None else None

    def get_user_with_preferences_row(
        self, user_id: int,
    ) -> tuple[UserAccount | None, sqlite3.Row | None]:
        """Read identity and optional preferences without processing rejected users' preferences."""
        row = get_db().execute(
            """
            SELECT
                users.id AS id,
                users.email AS email,
                users.display_name AS display_name,
                users.is_admin AS is_admin,
                users.status AS status,
                users.password_hash AS password_hash,
                users.auth_version AS auth_version,
                users.created_at AS created_at,
                users.updated_at AS updated_at,
                user_preferences.user_id AS preferences_user_id,
                user_preferences.theme_key AS preferences_theme_key,
                user_preferences.session_chat_order AS preferences_session_chat_order,
                user_preferences.frontend_mode AS preferences_frontend_mode,
                user_preferences.updated_at AS preferences_updated_at
            FROM users
            LEFT JOIN user_preferences ON user_preferences.user_id = users.id
            WHERE users.id = ? AND users.retired_at IS NULL
            """,
            (user_id,),
        ).fetchone()
        return self._map_user(row), row

    def map_joined_user_preferences(self, row: sqlite3.Row, *, user_id: int) -> UserPreferences:
        preferences = None
        if row["preferences_user_id"] is not None:
            preferences = {
                "user_id": row["preferences_user_id"],
                "theme_key": row["preferences_theme_key"],
                "session_chat_order": row["preferences_session_chat_order"],
                "frontend_mode": row["preferences_frontend_mode"],
                "updated_at": row["preferences_updated_at"],
            }
        return self._map_user_preferences(preferences, user_id=user_id)

    def list_users(self) -> list[UserAccount]:
        rows = get_db().execute("SELECT * FROM users WHERE retired_at IS NULL ORDER BY email ASC").fetchall()
        return [self._map_user(row) for row in rows]

    def get_user_preferences(self, user_id: int) -> UserPreferences:
        row = get_db().execute(
            """
            SELECT *
            FROM user_preferences
            WHERE user_id = ?
            """,
            (user_id,),
        ).fetchone()
        return self._map_user_preferences(row, user_id=user_id)

    def set_user_theme_key(self, user_id: int, theme_key: str, *, commit: bool = True) -> UserPreferences:
        normalized_theme_key = normalize_theme_key(theme_key)
        now = isoformat(utcnow())
        connection = get_db()
        connection.execute(
            """
            INSERT INTO user_preferences (
                user_id,
                theme_key,
                session_chat_order,
                frontend_mode,
                updated_at
            )
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                theme_key = excluded.theme_key,
                updated_at = excluded.updated_at
            """,
            (user_id, normalized_theme_key, DEFAULT_SESSION_CHAT_ORDER, DEFAULT_FRONTEND_MODE, now),
        )
        if commit:
            connection.commit()
        return self.get_user_preferences(user_id)

    def set_user_session_chat_order(self, user_id: int, session_chat_order: str, *, commit: bool = True) -> UserPreferences:
        normalized_order = normalize_session_chat_order(session_chat_order)
        now = isoformat(utcnow())
        connection = get_db()
        connection.execute(
            """
            INSERT INTO user_preferences (
                user_id,
                theme_key,
                session_chat_order,
                frontend_mode,
                updated_at
            )
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                session_chat_order = excluded.session_chat_order,
                updated_at = excluded.updated_at
            """,
            (user_id, DEFAULT_THEME_KEY, normalized_order, DEFAULT_FRONTEND_MODE, now),
        )
        if commit:
            connection.commit()
        return self.get_user_preferences(user_id)

    def list_recent_audit_events(
        self,
        *,
        limit: int = 40,
        offset: int = 0,
        query: str | None = None,
        event_type: str | None = None,
        campaign_slug: str | None = None,
    ) -> list[AuditEventRecord]:
        return self._list_audit_events(
            limit=limit,
            offset=offset,
            query=query,
            event_type=event_type,
            campaign_slug=campaign_slug,
        )

    @contextmanager
    def open_audit_export(
        self,
        *,
        query: str | None = None,
        event_type: str | None = None,
        campaign_slug: str | None = None,
        actor_or_target_user_id: int | None = None,
    ) -> Iterator[Iterator[AuditEventRecord]]:
        with open_readonly_request_database() as connection, closing(self._select_audit_events(
            connection,
            query=query,
            event_type=event_type,
            campaign_slug=campaign_slug,
            actor_or_target_user_id=actor_or_target_user_id,
        )) as cursor:
            yield (self._map_audit_event(row) for row in iter(cursor.fetchone, None))

    def count_recent_audit_events(
        self,
        *,
        query: str | None = None,
        event_type: str | None = None,
        campaign_slug: str | None = None,
    ) -> int:
        return self._count_audit_events(
            query=query,
            event_type=event_type,
            campaign_slug=campaign_slug,
        )

    def list_audit_events_for_user(
        self,
        user_id: int,
        *,
        limit: int = 20,
        offset: int = 0,
        query: str | None = None,
        event_type: str | None = None,
        campaign_slug: str | None = None,
    ) -> list[AuditEventRecord]:
        return self._list_audit_events(
            limit=limit,
            offset=offset,
            query=query,
            event_type=event_type,
            campaign_slug=campaign_slug,
            actor_or_target_user_id=user_id,
        )

    def count_audit_events_for_user(
        self,
        user_id: int,
        *,
        query: str | None = None,
        event_type: str | None = None,
        campaign_slug: str | None = None,
    ) -> int:
        return self._count_audit_events(
            query=query,
            event_type=event_type,
            campaign_slug=campaign_slug,
            actor_or_target_user_id=user_id,
        )

    def disable_user(
        self, user_id: int, *, actor_user_id: int | None, source: str,
        authorize: Callable[[], bool] | None = None,
        reviewed_auth_version: int | None = None,
    ) -> UserAccount | None:
        """Commit the account status, credential revocations, and audit together."""
        connection = get_db()
        if connection.in_transaction:
            raise RuntimeError("Account disable requires its own transaction.")
        with connection:
            connection.execute("BEGIN IMMEDIATE")
            if authorize is not None and not authorize():
                raise AccountDisableDenied()
            if reviewed_auth_version is not None:
                current = self.get_user_by_id(user_id)
                if current is None:
                    return None
                if current.auth_version != reviewed_auth_version or current.status == "disabled":
                    raise AccountDisableConfirmationConflict()
            now = isoformat(utcnow())
            updated = connection.execute(
                "UPDATE users SET status = 'disabled', auth_version = auth_version + 1, updated_at = ? WHERE id = ?",
                (now, user_id),
            )
            if updated.rowcount == 0:
                return None
            self._revoke_user_credentials(connection, user_id, now)
            user = self.get_user_by_id(user_id)
            if user is None:
                raise RuntimeError("Failed to read disabled user.")
            self.insert_audit_event(
                event_type="user_disabled", actor_user_id=actor_user_id, target_user_id=user_id,
                metadata={"source": source}, commit=False,
            )
        return user

    @staticmethod
    def _revoke_user_credentials(connection, user_id: int, timestamp: str) -> None:
        connection.execute(
            "UPDATE sessions SET revoked_at = COALESCE(revoked_at, ?) WHERE user_id = ?",
            (timestamp, user_id),
        )
        connection.execute(
            "UPDATE api_tokens SET revoked_at = COALESCE(revoked_at, ?) WHERE user_id = ?",
            (timestamp, user_id),
        )

    def enable_user(self, user_id: int, *, commit: bool = True) -> UserAccount:
        user = self.get_user_by_id(user_id)
        if user is None:
            raise RuntimeError("Cannot enable a missing user.")

        restored_status = "active" if user.password_hash else "invited"
        now = isoformat(utcnow())
        connection = get_db()
        connection.execute(
            "UPDATE users SET status = ?, auth_version = auth_version + 1, updated_at = ? WHERE id = ?",
            (restored_status, now, user_id),
        )
        if commit:
            connection.commit()
        enabled_user = self.get_user_by_id(user_id)
        if enabled_user is None:
            raise RuntimeError("Failed to re-enable user.")
        return enabled_user

    @contextmanager
    def _account_mutation(self, authorize: Callable[[], bool] | None = None):
        connection = get_db()
        if connection.in_transaction:
            raise RuntimeError("Account mutations require their own transaction.")
        connection.execute("BEGIN IMMEDIATE")
        with connection:
            if authorize is not None and not authorize():
                raise AccountAdminDenied()
            yield connection

    def _require_account(self, user_id: int) -> UserAccount:
        user = self.get_user_by_id(user_id)
        if user is None:
            raise AccountAdminTargetMissing()
        return user

    def change_account_membership(
        self, user_id: int, campaign_slug: str, *, actor_user_id: int | None, source: str,
        role: str | None = None, status: str = "removed", authorize: Callable[[], bool] | None = None,
        expected_existing: bool | None = None,
    ) -> CampaignMembership:
        """Save membership and its audit. An omitted role removes an existing membership."""
        with self._account_mutation(authorize):
            self._require_account(user_id)
            previous = self.get_membership(user_id, campaign_slug, statuses=None)
            if expected_existing is False and previous is not None:
                raise AccountAdminValidationError(
                    "This account already has a membership for that campaign. Open it from Current memberships."
                )
            if expected_existing is True and previous is None:
                raise AccountAdminValidationError("This membership no longer exists. Choose a campaign to add a membership.")
            if role is None:
                if previous is None:
                    raise AccountAdminValidationError("Choose a valid membership to remove.")
                if previous.status == "removed":
                    raise AccountAdminValidationError("That membership is already removed.")
                role = previous.role
                status = "removed"
            membership = self.upsert_membership(user_id, campaign_slug, role=role, status=status, commit=False)
            if previous is None or previous.status == "removed":
                event_type = "membership_created"
            elif membership.status == "removed":
                event_type = "membership_removed"
            else:
                event_type = "membership_role_changed"
            self.insert_audit_event(
                event_type=event_type, actor_user_id=actor_user_id, target_user_id=user_id,
                campaign_slug=campaign_slug,
                metadata={"role": membership.role, "status": membership.status, "source": source},
            )
            return membership

    def create_invited_account(
        self, email: str, display_name: str, *, is_admin: bool, expires_in: timedelta,
        actor_user_id: int | None, source: str, campaign_slug: str | None = None,
        campaign_role: str | None = None, authorize: Callable[[], bool] | None = None,
    ) -> tuple[UserAccount, str]:
        with self._account_mutation(authorize):
            if self.get_user_by_email(email) is not None:
                raise AccountInviteDuplicateEmail(f"User already exists: {email}")
            user = self.create_user(email, display_name, is_admin=is_admin, status="invited", commit=False)
            token = self.issue_invite_token(
                user.id, expires_in=expires_in, created_by_user_id=actor_user_id, commit=False,
            )
            self.insert_audit_event(
                event_type="user_created", actor_user_id=actor_user_id, target_user_id=user.id,
                metadata={"is_admin": is_admin, "source": source},
            )
            self.insert_audit_event(
                event_type="user_invited", actor_user_id=actor_user_id, target_user_id=user.id,
                metadata={"source": source},
            )
            if campaign_slug is not None and campaign_role is not None:
                membership = self.upsert_membership(user.id, campaign_slug, role=campaign_role, commit=False)
                self.insert_audit_event(
                    event_type="membership_created", actor_user_id=actor_user_id, target_user_id=user.id,
                    campaign_slug=campaign_slug,
                    metadata={"role": membership.role, "status": membership.status, "source": source},
                )
            return user, token

    def issue_account_access_link(
        self, user_id: int, *, invite: bool, expires_in: timedelta, actor_user_id: int | None,
        source: str, authorize: Callable[[], bool] | None = None,
    ) -> str:
        with self._account_mutation(authorize):
            user = self._require_account(user_id)
            if invite:
                if user.status != "invited":
                    raise AccountAdminValidationError("Invite links are only available for invited users.")
                issue, event = self.issue_invite_token, "user_invited"
            else:
                if not user.is_active:
                    raise AccountAdminValidationError("Password resets are only available for active users.")
                issue, event = self.issue_password_reset_token, "password_reset_issued"
            token = issue(user.id, expires_in=expires_in, created_by_user_id=actor_user_id, commit=False)
            self.insert_audit_event(
                event_type=event, actor_user_id=actor_user_id, target_user_id=user.id,
                metadata={"source": source},
            )
            return token

    def reenable_account(
        self, user_id: int, *, actor_user_id: int | None, source: str,
        authorize: Callable[[], bool] | None = None,
    ) -> UserAccount:
        with self._account_mutation(authorize):
            user = self._require_account(user_id)
            if user.status != "disabled":
                raise AccountAdminValidationError("Only disabled users can be re-enabled.")
            enabled = self.enable_user(user_id, commit=False)
            self.insert_audit_event(
                event_type="user_enabled", actor_user_id=actor_user_id, target_user_id=user_id,
                metadata={"status": enabled.status, "source": source},
            )
            return enabled

    def update_user_display_preferences(
        self, user_id: int, *, theme_key: str | None, session_chat_order: str | None,
    ) -> UserPreferences:
        with self._account_mutation():
            current = self.get_user_preferences(user_id)
            if theme_key is not None and theme_key != current.theme_key:
                self.set_user_theme_key(user_id, theme_key, commit=False)
            if session_chat_order is not None and session_chat_order != current.session_chat_order:
                self.set_user_session_chat_order(user_id, session_chat_order, commit=False)
            return self.get_user_preferences(user_id)

    def delete_user(
        self,
        user_id: int,
        *,
        confirm_account: str | None = None,
        confirm_email: str | None = None,
        actor_user_id: int | None = None,
        source: str | None = None,
        authorize: Callable[[], bool] | None = None,
    ) -> UserAccount | None:
        with self._account_mutation(authorize) as connection:
            user = self._map_user(
                connection.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            )
            if user is None or user.retired_at is not None:
                return None
            if not matches_user_deletion_confirmation(
                user,
                confirm_account=confirm_account,
                confirm_email=confirm_email,
            ):
                raise UserDeletionConfirmationConflict()

            has_history = self._has_account_history(connection, user_id)
            for table in _ACCOUNT_ACCESS_TABLES:
                connection.execute(f"DELETE FROM {table} WHERE user_id = ?", (user_id,))
            for table in ("invite_tokens", "password_reset_tokens", "api_tokens"):
                connection.execute(
                    f"UPDATE {table} SET created_by_user_id = NULL WHERE created_by_user_id = ?",
                    (user_id,),
                )

            if has_history:
                now = isoformat(utcnow())
                cursor = connection.execute(
                    """
                    UPDATE users SET email = ?, display_name = ?,
                        is_admin = 0, status = 'disabled', password_hash = NULL,
                        auth_version = auth_version + 1, updated_at = ?, retired_at = ?
                    WHERE id = ? AND retired_at IS NULL
                    RETURNING *
                    """,
                    (
                        f"retired-{user_id}-{secrets.token_hex(16)}@accounts.invalid",
                        _RETIRED_ACCOUNT_LABEL, now, now, user_id,
                    ),
                )
                result = self._map_user(cursor.fetchone())
                cursor.fetchall()
                if result is None:
                    raise RuntimeError("Failed to anonymize user.")
                from .campaign_session_store import CampaignSessionStore

                CampaignSessionStore().anonymize_account_attribution(
                    user_id, display_name=_RETIRED_ACCOUNT_LABEL, actor_user_id=actor_user_id,
                )
            else:
                cursor = connection.execute("DELETE FROM users WHERE id = ?", (user_id,))
                if cursor.rowcount != 1:
                    raise RuntimeError("Failed to delete user.")
                result = user

            if source is not None:
                self.insert_audit_event(
                    event_type="user_deleted",
                    actor_user_id=actor_user_id,
                    target_user_id=user_id if has_history else None,
                    metadata={
                        "deleted_user_id": user_id,
                        "status": user.status,
                        "is_admin": user.is_admin,
                        "source": source,
                        "disposition": "anonymized" if has_history else "hard_deleted",
                    },
                )
        return result

    @staticmethod
    def _has_account_history(connection, user_id: int) -> bool:
        """Treat references outside account access and preferences as history."""
        relations = connection.execute(
            """
            SELECT schema.name AS table_name, reference.[from] AS column_name
            FROM sqlite_schema AS schema
            JOIN pragma_foreign_key_list(schema.name) AS reference
            WHERE schema.type = 'table' AND reference.[table] = 'users'
            """
        ).fetchall()
        for relation in relations:
            table, column = relation["table_name"], relation["column_name"]
            if table in _ACCOUNT_ACCESS_TABLES:
                continue
            # Names come from the database schema and are quoted as identifiers.
            table = '"' + table.replace('"', '""') + '"'
            column = '"' + column.replace('"', '""') + '"'
            if connection.execute(f"SELECT 1 FROM {table} WHERE {column} = ? LIMIT 1", (user_id,)).fetchone():
                return True
        # Session recipients are identity references without a declared FK.
        return connection.execute(
            """
            SELECT 1 FROM campaign_session_messages
            WHERE recipient_scope = 'player' AND recipient_user_id = ? LIMIT 1
            """,
            (user_id,),
        ).fetchone() is not None

    def list_admin_user_relationships(
        self, user_ids: list[int],
    ) -> tuple[dict[int, list[CampaignMembership]], dict[int, list[CharacterAssignment]]]:
        memberships: dict[int, list[CampaignMembership]] = defaultdict(list)
        assignments: dict[int, list[CharacterAssignment]] = defaultdict(list)
        if not user_ids:
            return memberships, assignments

        connection = get_db()
        parameters = (json.dumps(user_ids),)
        membership_rows = connection.execute(
            """
            SELECT * FROM campaign_memberships
            WHERE user_id IN (SELECT value FROM json_each(?))
              AND status IN ('active', 'invited', 'removed')
            ORDER BY user_id, campaign_slug
            """,
            parameters,
        ).fetchall()
        for row in membership_rows:
            membership = self._map_membership(row)
            memberships[membership.user_id].append(membership)
        assignment_rows = connection.execute(
            """
            SELECT * FROM character_assignments
            WHERE user_id IN (SELECT value FROM json_each(?))
            ORDER BY user_id, campaign_slug, character_slug
            """,
            parameters,
        ).fetchall()
        for row in assignment_rows:
            assignment = self._map_assignment(row)
            assignments[assignment.user_id].append(assignment)
        return memberships, assignments

    def list_memberships_for_user(
        self,
        user_id: int,
        *,
        statuses: tuple[str, ...] = ("active",),
    ) -> list[CampaignMembership]:
        rows = get_db().execute(
            "SELECT * FROM campaign_memberships WHERE user_id = ? ORDER BY campaign_slug ASC",
            (user_id,),
        ).fetchall()
        memberships = [self._map_membership(row) for row in rows]
        return [membership for membership in memberships if membership.status in statuses]

    def list_campaign_user_memberships(
        self,
        campaign_slug: str,
        *,
        statuses: tuple[str, ...] | None = ("active",),
        roles: tuple[str, ...] | None = None,
        user_statuses: tuple[str, ...] | None = ("active",),
    ) -> list[tuple[UserAccount, CampaignMembership]]:
        conditions = ["membership.campaign_slug = ?"]
        params: list[Any] = [campaign_slug]
        if statuses is not None:
            if not statuses:
                return []
            placeholders = ", ".join("?" for _ in statuses)
            conditions.append(f"membership.status IN ({placeholders})")
            params.extend(statuses)
        if roles is not None:
            if not roles:
                return []
            placeholders = ", ".join("?" for _ in roles)
            conditions.append(f"membership.role IN ({placeholders})")
            params.extend(roles)
        if user_statuses is not None:
            if not user_statuses:
                return []
            placeholders = ", ".join("?" for _ in user_statuses)
            conditions.append(f"account.status IN ({placeholders})")
            params.extend(user_statuses)

        rows = get_db().execute(
            f"""
            SELECT
                account.id AS user_id,
                account.email AS user_email,
                account.display_name AS user_display_name,
                account.is_admin AS user_is_admin,
                account.status AS user_status,
                account.password_hash AS user_password_hash,
                account.auth_version AS user_auth_version,
                account.created_at AS user_created_at,
                account.updated_at AS user_updated_at,
                membership.id AS membership_id,
                membership.user_id AS membership_user_id,
                membership.campaign_slug AS membership_campaign_slug,
                membership.role AS membership_role,
                membership.status AS membership_status,
                membership.created_at AS membership_created_at,
                membership.updated_at AS membership_updated_at
            FROM campaign_memberships AS membership
            JOIN users AS account ON account.id = membership.user_id
            WHERE {" AND ".join(conditions)}
            ORDER BY lower(account.display_name), lower(account.email)
            """,
            tuple(params),
        ).fetchall()

        results: list[tuple[UserAccount, CampaignMembership]] = []
        for row in rows:
            user = UserAccount(
                id=int(row["user_id"]),
                email=str(row["user_email"]),
                display_name=str(row["user_display_name"]),
                is_admin=bool(row["user_is_admin"]),
                status=str(row["user_status"]),
                password_hash=row["user_password_hash"],
                auth_version=int(row["user_auth_version"]),
                created_at=parse_timestamp(row["user_created_at"]) or utcnow(),
                updated_at=parse_timestamp(row["user_updated_at"]) or utcnow(),
            )
            membership = CampaignMembership(
                id=int(row["membership_id"]),
                user_id=int(row["membership_user_id"]),
                campaign_slug=str(row["membership_campaign_slug"]),
                role=str(row["membership_role"]),
                status=str(row["membership_status"]),
                created_at=parse_timestamp(row["membership_created_at"]) or utcnow(),
                updated_at=parse_timestamp(row["membership_updated_at"]) or utcnow(),
            )
            results.append((user, membership))
        return results

    def get_membership(
        self,
        user_id: int,
        campaign_slug: str,
        *,
        statuses: tuple[str, ...] | None = ("active",),
    ) -> CampaignMembership | None:
        row = get_db().execute(
            "SELECT * FROM campaign_memberships WHERE user_id = ? AND campaign_slug = ?",
            (user_id, campaign_slug),
        ).fetchone()
        membership = self._map_membership(row)
        if membership is None:
            return None
        if statuses is not None and membership.status not in statuses:
            return None
        return membership

    def upsert_membership(
        self,
        user_id: int,
        campaign_slug: str,
        *,
        role: str,
        status: str = "active",
        commit: bool = True,
    ) -> CampaignMembership:
        now = isoformat(utcnow())
        existing = self.get_membership(user_id, campaign_slug, statuses=None)
        connection = get_db()
        if existing is None:
            connection.execute(
                """
                INSERT INTO campaign_memberships (
                    user_id,
                    campaign_slug,
                    role,
                    status,
                    created_at,
                    updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (user_id, campaign_slug, role, status, now, now),
            )
        else:
            connection.execute(
                """
                UPDATE campaign_memberships
                SET role = ?, status = ?, updated_at = ?
                WHERE user_id = ? AND campaign_slug = ?
                """,
                (role, status, now, user_id, campaign_slug),
            )
        if commit:
            connection.commit()
        membership = self.get_membership(user_id, campaign_slug, statuses=None)
        if membership is None:
            raise RuntimeError("Failed to persist campaign membership.")
        return membership

    def list_campaign_visibility_settings(self, campaign_slug: str) -> list[CampaignVisibilitySetting]:
        rows = get_db().execute(
            """
            SELECT *
            FROM campaign_visibility_settings
            WHERE campaign_slug = ?
            ORDER BY scope ASC
            """,
            (campaign_slug,),
        ).fetchall()
        return [self._map_visibility_setting(row) for row in rows]

    def get_campaign_visibility_setting(
        self,
        campaign_slug: str,
        scope: str,
    ) -> CampaignVisibilitySetting | None:
        row = get_db().execute(
            """
            SELECT *
            FROM campaign_visibility_settings
            WHERE campaign_slug = ? AND scope = ?
            """,
            (campaign_slug, scope),
        ).fetchone()
        return self._map_visibility_setting(row)

    def upsert_campaign_visibility_setting(
        self,
        campaign_slug: str,
        scope: str,
        *,
        visibility: str,
        updated_by_user_id: int | None = None,
        commit: bool = True,
    ) -> CampaignVisibilitySetting:
        now = isoformat(utcnow())
        connection = get_db()
        connection.execute(
            """
            INSERT INTO campaign_visibility_settings (
                campaign_slug,
                scope,
                visibility,
                updated_at,
                updated_by_user_id
            )
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(campaign_slug, scope) DO UPDATE SET
                visibility = excluded.visibility,
                updated_at = excluded.updated_at,
                updated_by_user_id = excluded.updated_by_user_id
            """,
            (
                campaign_slug,
                scope,
                visibility,
                now,
                updated_by_user_id,
            ),
        )
        if commit:
            connection.commit()
        setting = self.get_campaign_visibility_setting(campaign_slug, scope)
        if setting is None:
            raise RuntimeError("Failed to persist campaign visibility setting.")
        return setting

    def get_character_assignment(
        self,
        campaign_slug: str,
        character_slug: str,
    ) -> CharacterAssignment | None:
        row = get_db().execute(
            """
            SELECT * FROM character_assignments
            WHERE campaign_slug = ? AND character_slug = ?
            """,
            (campaign_slug, character_slug),
        ).fetchone()
        return self._map_assignment(row)

    def list_character_assignment_owner_names(self, campaign_slugs: tuple[str, ...]) -> dict[tuple[str, str], str]:
        if not campaign_slugs:
            return {}
        placeholders = ", ".join("?" for _ in campaign_slugs)
        rows = get_db().execute(
            f"""
            SELECT assignment.campaign_slug, assignment.character_slug, account.display_name
            FROM character_assignments AS assignment
            LEFT JOIN users AS account ON account.id = assignment.user_id AND account.retired_at IS NULL
            WHERE assignment.campaign_slug IN ({placeholders})
            """,
            campaign_slugs,
        ).fetchall()
        return {
            (row["campaign_slug"], row["character_slug"]): row["display_name"] or "Assigned account"
            for row in rows
        }

    def list_session_recipient_assignments(self, campaign_slug: str) -> list[tuple[int, str, str | None]]:
        """Read ordered eligible players and their optional assignment identities."""
        rows = get_db().execute(
            """
            SELECT account.id, account.display_name, assignment.character_slug
            FROM campaign_memberships AS membership
            JOIN users AS account ON account.id = membership.user_id
            LEFT JOIN character_assignments AS assignment
              ON assignment.campaign_slug = membership.campaign_slug AND assignment.user_id = account.id
            WHERE membership.campaign_slug = ? AND membership.status = 'active'
              AND membership.role = 'player' AND account.status = 'active'
            ORDER BY lower(account.display_name), lower(account.email), assignment.character_slug
            """,
            (campaign_slug,),
        ).fetchall()
        return [(row["id"], row["display_name"], row["character_slug"]) for row in rows]

    def list_character_assignments_for_user(
        self,
        user_id: int,
        *,
        campaign_slug: str | None = None,
    ) -> list[CharacterAssignment]:
        if campaign_slug is None:
            rows = get_db().execute(
                "SELECT * FROM character_assignments WHERE user_id = ? ORDER BY campaign_slug, character_slug",
                (user_id,),
            ).fetchall()
        else:
            rows = get_db().execute(
                """
                SELECT * FROM character_assignments
                WHERE user_id = ? AND campaign_slug = ?
                ORDER BY character_slug
                """,
                (user_id, campaign_slug),
            ).fetchall()
        return [self._map_assignment(row) for row in rows]

    def summarize_session_readiness_assignments(
        self,
        campaign_slug: str,
        *,
        available_character_slugs: tuple[str, ...],
        limit: int = 51,
    ) -> SessionReadinessAssignmentSummary:
        """Summarize active player-owner assignments without exposing account rows."""

        parsed_limit = int(limit)
        if parsed_limit < 1 or parsed_limit > 51:
            raise ValueError("Session readiness assignment limit is invalid.")
        available = frozenset(str(value) for value in available_character_slugs)
        if len(available) > 50 or any(not value for value in available):
            raise ValueError("Session readiness Character roster is invalid.")

        rows = get_db().execute(
            """
            SELECT
                assignment.character_slug,
                user.status AS user_status,
                membership.role AS membership_role,
                membership.status AS membership_status
            FROM character_assignments AS assignment
            LEFT JOIN users AS user ON user.id = assignment.user_id
            LEFT JOIN campaign_memberships AS membership
              ON membership.user_id = assignment.user_id
             AND membership.campaign_slug = assignment.campaign_slug
            WHERE assignment.campaign_slug = ?
            ORDER BY assignment.character_slug
            LIMIT ?
            """,
            (campaign_slug, parsed_limit),
        ).fetchall()

        valid_count = 0
        has_dangling = len(rows) > 50
        for row in rows[:50]:
            is_valid = (
                str(row["character_slug"]) in available
                and str(row["user_status"] or "") == "active"
                and str(row["membership_role"] or "") == "player"
                and str(row["membership_status"] or "") == "active"
            )
            if is_valid:
                valid_count += 1
            else:
                has_dangling = True

        return SessionReadinessAssignmentSummary(
            valid_assignment_count=valid_count,
            has_dangling_assignments=has_dangling,
        )

    def upsert_character_assignment(
        self,
        user_id: int,
        campaign_slug: str,
        character_slug: str,
        *,
        assignment_type: str = "owner",
        commit: bool = True,
    ) -> CharacterAssignment:
        connection = get_db()
        if not connection.in_transaction:
            connection.execute("BEGIN IMMEDIATE")
        try:
            existing = self.get_character_assignment(campaign_slug, character_slug)
            now = utcnow()
            if existing is None:
                connection.execute(
                    """
                    INSERT INTO character_assignments (
                        user_id, campaign_slug, character_slug, assignment_type, created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (user_id, campaign_slug, character_slug, assignment_type, isoformat(now), now.isoformat()),
                )
            else:
                # Advance the assignment marker even when ownership changes
                # twice in one clock tick or the clock moves backwards.
                updated = max(now, existing.updated_at + timedelta(microseconds=1))
                connection.execute(
                    """
                    UPDATE character_assignments
                    SET user_id = ?, assignment_type = ?, updated_at = ?
                    WHERE campaign_slug = ? AND character_slug = ?
                    """,
                    (user_id, assignment_type, updated.isoformat(), campaign_slug, character_slug),
                )
            assignment = self.get_character_assignment(campaign_slug, character_slug)
            if assignment is None:
                raise RuntimeError("Failed to persist character assignment.")
            if commit:
                connection.commit()
            return assignment
        except BaseException:
            if commit:
                connection.rollback()
            raise

    def delete_character_assignment(
        self,
        campaign_slug: str,
        character_slug: str,
        *,
        commit: bool = True,
    ) -> CharacterAssignment | None:
        assignment = self.get_character_assignment(campaign_slug, character_slug)
        if assignment is None:
            return None

        connection = get_db()
        connection.execute(
            """
            DELETE FROM character_assignments
            WHERE campaign_slug = ? AND character_slug = ?
            """,
            (campaign_slug, character_slug),
        )
        if commit:
            connection.commit()
        return assignment

    def issue_invite_token(
        self,
        user_id: int,
        *,
        expires_in: timedelta,
        created_by_user_id: int | None = None,
        commit: bool = True,
    ) -> str:
        return self._issue_token(
            "invite_tokens",
            user_id,
            expires_in=expires_in,
            created_by_user_id=created_by_user_id,
            commit=commit,
        )

    def issue_password_reset_token(
        self,
        user_id: int,
        *,
        expires_in: timedelta,
        created_by_user_id: int | None = None,
        commit: bool = True,
    ) -> str:
        return self._issue_token(
            "password_reset_tokens",
            user_id,
            expires_in=expires_in,
            created_by_user_id=created_by_user_id,
            commit=commit,
        )

    def get_valid_invite(
        self,
        raw_token: str,
    ) -> tuple[InviteTokenRecord, UserAccount] | None:
        row = self._get_valid_token_row("invite_tokens", raw_token)
        if row is None:
            return None

        token_record = self._map_invite_token(row)
        user = self.get_user_by_id(token_record.user_id)
        if user is None or user.status == "disabled":
            return None
        return token_record, user

    def get_valid_password_reset(
        self,
        raw_token: str,
    ) -> tuple[PasswordResetTokenRecord, UserAccount] | None:
        row = self._get_valid_token_row("password_reset_tokens", raw_token)
        if row is None:
            return None

        token_record = self._map_password_reset_token(row)
        user = self.get_user_by_id(token_record.user_id)
        if user is None or not user.is_active:
            return None
        return token_record, user

    def complete_password_reset(self, raw_token: str, *, password_hash: str) -> UserAccount | None:
        return self._complete_account_transition(raw_token, password_hash=password_hash, invite=False)

    def complete_invite(
        self, raw_token: str, *, display_name: str, password_hash: str
    ) -> UserAccount | None:
        return self._complete_account_transition(
            raw_token, password_hash=password_hash, invite=True, display_name=display_name
        )

    def _complete_account_transition(
        self,
        raw_token: str,
        *,
        password_hash: str,
        invite: bool,
        display_name: str | None = None,
    ) -> UserAccount | None:
        """Commit one eligible account transition; session delivery belongs to the caller.

        Hashing is deliberately completed before reserving the writer. All token
        and account eligibility is checked again after that reservation. This
        operation owns its transaction and never commits a caller's pending work.
        """
        connection = get_db()
        if connection.in_transaction:
            raise RuntimeError("Account transitions require their own transaction.")
        table = "invite_tokens" if invite else "password_reset_tokens"
        status = "invited" if invite else "active"
        token_hash = hash_token(raw_token)
        connection.execute("BEGIN IMMEDIATE")
        try:
            now = utcnow()
            row = connection.execute(
                f"""
                SELECT token.* FROM {table} AS token
                JOIN users ON users.id = token.user_id
                WHERE token.token_hash = ? AND token.used_at IS NULL AND users.status = ?
                """,
                (token_hash, status),
            ).fetchone()
            expires_at = parse_timestamp(row["expires_at"]) if row is not None else None
            if expires_at is None or expires_at <= now:
                connection.rollback()
                return None

            user_id = int(row["user_id"])
            timestamp = isoformat(now)
            consumed = connection.execute(
                f"""
                UPDATE {table} SET used_at = ?
                WHERE id = ? AND token_hash = ? AND used_at IS NULL AND expires_at = ?
                    AND EXISTS (SELECT 1 FROM users WHERE id = ? AND status = ?)
                """,
                (timestamp, row["id"], token_hash, row["expires_at"], user_id, status),
            )
            if consumed.rowcount != 1:
                connection.rollback()
                return None

            updated = connection.execute(
                """
                UPDATE users
                SET password_hash = ?, status = 'active',
                    display_name = CASE WHEN ? THEN ? ELSE display_name END,
                    auth_version = auth_version + 1, updated_at = ?
                WHERE id = ? AND status = ?
                """,
                (password_hash, invite, (display_name or "").strip(), timestamp, user_id, status),
            )
            if updated.rowcount != 1:
                raise RuntimeError("Failed to update account transition.")
            self._revoke_user_credentials(connection, user_id, timestamp)
            user = self.get_user_by_id(user_id)
            if user is None:
                raise RuntimeError("Failed to read completed account transition.")
            self.insert_audit_event(
                event_type="user_activated" if invite else "password_reset_completed",
                actor_user_id=user_id,
                target_user_id=user_id,
                metadata={"via": "invite" if invite else "reset_token"},
                commit=False,
            )
            connection.commit()
            return user
        except BaseException:
            connection.rollback()
            raise

    def create_session(
        self,
        user_id: int,
        *,
        expires_in: timedelta,
        user_agent: str | None = None,
        ip_address: str | None = None,
        expected_auth_version: int | None = None,
    ) -> tuple[str, SessionRecord]:
        raw_token = generate_token()
        token_hash = hash_token(raw_token)
        now = utcnow()
        expires_at = now + expires_in
        connection = get_db()
        self._insert_account_credential(
            connection,
            """
            INSERT INTO sessions (
                user_id,
                token_hash,
                created_at,
                last_seen_at,
                expires_at,
                revoked_at,
                user_agent,
                ip_address
            )
            SELECT id, ?, ?, ?, ?, NULL, ?, ?
            FROM users
            WHERE id = ? AND status = 'active' AND auth_version = COALESCE(?, auth_version)
            """,
            (
                token_hash,
                isoformat(now),
                isoformat(now),
                isoformat(expires_at),
                user_agent,
                ip_address,
                user_id,
                expected_auth_version,
            ),
        )
        session_record = self.get_active_session(raw_token)
        if session_record is None:
            raise RuntimeError("Failed to persist session.")
        return raw_token, session_record

    def get_active_session(self, raw_token: str) -> SessionRecord | None:
        row = get_db().execute(
            """
            SELECT * FROM sessions
            WHERE token_hash = ?
            """,
            (hash_token(raw_token),),
        ).fetchone()
        session_record = self._map_session(row)
        if session_record is None:
            return None
        if session_record.revoked_at is not None:
            return None
        if session_record.expires_at <= utcnow():
            return None
        return session_record

    def touch_session(self, session_id: int, *, at: datetime | None = None) -> None:
        connection = get_db()
        connection.execute(
            "UPDATE sessions SET last_seen_at = ? WHERE id = ?",
            (isoformat(at or utcnow()), session_id),
        )
        connection.commit()

    def revoke_session(self, session_id: int) -> None:
        now = isoformat(utcnow())
        connection = get_db()
        connection.execute(
            "UPDATE sessions SET revoked_at = COALESCE(revoked_at, ?) WHERE id = ?",
            (now, session_id),
        )
        connection.commit()

    def create_api_token(
        self,
        user_id: int,
        *,
        label: str,
        expires_in: timedelta | None = None,
        created_by_user_id: int | None = None,
        expected_auth_version: int | None = None,
    ) -> tuple[str, ApiTokenRecord]:
        normalized_label = label.strip()
        if not normalized_label:
            raise ValueError("API token label is required.")

        raw_token = generate_token()
        token_hash = hash_token(raw_token)
        now = utcnow()
        expires_at = now + expires_in if expires_in is not None else None
        connection = get_db()
        cursor = self._insert_account_credential(
            connection,
            """
            INSERT INTO api_tokens (
                user_id,
                label,
                token_hash,
                created_at,
                last_used_at,
                expires_at,
                revoked_at,
                created_by_user_id
            )
            SELECT id, ?, ?, ?, ?, ?, NULL, ?
            FROM users
            WHERE id = ? AND status = 'active' AND auth_version = COALESCE(?, auth_version)
            """,
            (
                normalized_label,
                token_hash,
                isoformat(now),
                isoformat(now),
                isoformat(expires_at) if expires_at is not None else None,
                created_by_user_id,
                user_id,
                expected_auth_version,
            ),
        )
        token_record = self.get_api_token_by_id(int(cursor.lastrowid))
        if token_record is None:
            raise RuntimeError("Failed to persist API token.")
        return raw_token, token_record

    @staticmethod
    def _insert_account_credential(connection, sql: str, parameters: tuple):
        if connection.in_transaction:
            raise RuntimeError("Account credentials require their own transaction.")
        with connection:
            inserted = connection.execute(sql, parameters)
            if inserted.rowcount != 1:
                raise CredentialIssueConflict()
        return inserted

    def get_api_token_by_id(self, token_id: int) -> ApiTokenRecord | None:
        row = get_db().execute("SELECT * FROM api_tokens WHERE id = ?", (token_id,)).fetchone()
        return self._map_api_token(row)

    def list_api_tokens_for_user(self, user_id: int, *, connection=None) -> list[ApiTokenRecord]:
        connection = get_db() if connection is None else connection
        rows = connection.execute(
            """
            SELECT *
            FROM api_tokens
            WHERE user_id = ?
            ORDER BY created_at DESC, id DESC
            """,
            (user_id,),
        ).fetchall()
        return [self._map_api_token(row) for row in rows]

    def get_active_api_token(self, raw_token: str) -> ApiTokenRecord | None:
        row = get_db().execute(
            """
            SELECT *
            FROM api_tokens
            WHERE token_hash = ?
            """,
            (hash_token(raw_token),),
        ).fetchone()
        token_record = self._map_api_token(row)
        if token_record is None or not token_record.is_active:
            return None
        return token_record

    def touch_api_token(self, token_id: int, *, at: datetime | None = None) -> None:
        connection = get_db()
        connection.execute(
            "UPDATE api_tokens SET last_used_at = ? WHERE id = ?",
            (isoformat(at or utcnow()), token_id),
        )
        connection.commit()

    def revoke_api_token(self, token_id: int) -> ApiTokenRecord | None:
        token_record = self.get_api_token_by_id(token_id)
        if token_record is None:
            return None

        connection = get_db()
        connection.execute(
            "UPDATE api_tokens SET revoked_at = COALESCE(revoked_at, ?) WHERE id = ?",
            (isoformat(utcnow()), token_id),
        )
        connection.commit()
        return self.get_api_token_by_id(token_id)

    def write_audit_event(
        self,
        *,
        event_type: str,
        actor_user_id: int | None = None,
        target_user_id: int | None = None,
        campaign_slug: str | None = None,
        character_slug: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        self.insert_audit_event(
            event_type=event_type,
            actor_user_id=actor_user_id,
            target_user_id=target_user_id,
            campaign_slug=campaign_slug,
            character_slug=character_slug,
            metadata=metadata,
            commit=True,
        )

    def insert_audit_event(
        self,
        *,
        event_type: str,
        actor_user_id: int | None = None,
        target_user_id: int | None = None,
        campaign_slug: str | None = None,
        character_slug: str | None = None,
        metadata: dict[str, Any] | None = None,
        commit: bool = False,
    ) -> None:
        """Insert one sanitized audit row, optionally inside a caller transaction."""

        sanitized_metadata = self._sanitize_audit_metadata(metadata or {})
        connection = get_db()
        cursor = connection.execute(
            """
            INSERT INTO auth_audit_log (
                actor_user_id,
                target_user_id,
                campaign_slug,
                character_slug,
                event_type,
                metadata_json,
                created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                actor_user_id,
                target_user_id,
                campaign_slug,
                character_slug,
                event_type,
                serialize_audit_metadata(sanitized_metadata, event_type=event_type),
                isoformat(utcnow()),
            ),
        )
        from .character_item_receipts import ITEM_EVENTS, classify_inserted_receipt
        if event_type in ITEM_EVENTS:
            classify_inserted_receipt(connection, cursor.lastrowid)
        if commit:
            connection.commit()

    def sanitize_audit_metadata(self, metadata: dict[str, Any]) -> dict[str, Any]:
        """Return the same bounded, redacted metadata accepted by audit storage."""

        return self._sanitize_audit_metadata(metadata)

    def _list_audit_events(
        self,
        *,
        limit: int,
        offset: int = 0,
        query: str | None = None,
        event_type: str | None = None,
        campaign_slug: str | None = None,
        actor_or_target_user_id: int | None = None,
    ) -> list[AuditEventRecord]:
        with closing(self._select_audit_events(
            get_db(),
            limit=limit,
            offset=offset,
            query=query,
            event_type=event_type,
            campaign_slug=campaign_slug,
            actor_or_target_user_id=actor_or_target_user_id,
        )) as cursor:
            return [self._map_audit_event(row) for row in cursor.fetchall()]

    def _select_audit_events(
        self,
        connection,
        *,
        limit: int | None = None,
        offset: int = 0,
        query: str | None = None,
        event_type: str | None = None,
        campaign_slug: str | None = None,
        actor_or_target_user_id: int | None = None,
    ):
        where_clause, parameters = self._build_audit_filter_clause(
            query=query,
            event_type=event_type,
            campaign_slug=campaign_slug,
            actor_or_target_user_id=actor_or_target_user_id,
        )
        window = ""
        if limit is not None:
            window = "LIMIT ? OFFSET ?"
            parameters.extend((limit, max(0, offset)))
        return connection.execute(
            f"""
            SELECT
                log.*,
                actor.display_name AS actor_display_name,
                CASE WHEN actor.retired_at IS NULL THEN actor.email END AS actor_email,
                target.display_name AS target_display_name,
                CASE WHEN target.retired_at IS NULL THEN target.email END AS target_email
            FROM auth_audit_log AS log
            LEFT JOIN users AS actor ON actor.id = log.actor_user_id
            LEFT JOIN users AS target ON target.id = log.target_user_id
            {where_clause}
            ORDER BY log.created_at DESC, log.id DESC
            {window}
            """,
            parameters,
        )

    def _count_audit_events(
        self,
        *,
        query: str | None = None,
        event_type: str | None = None,
        campaign_slug: str | None = None,
        actor_or_target_user_id: int | None = None,
    ) -> int:
        where_clause, parameters = self._build_audit_filter_clause(
            query=query,
            event_type=event_type,
            campaign_slug=campaign_slug,
            actor_or_target_user_id=actor_or_target_user_id,
        )
        row = get_db().execute(
            f"""
            SELECT COUNT(*) AS count
            FROM auth_audit_log AS log
            LEFT JOIN users AS actor ON actor.id = log.actor_user_id
            LEFT JOIN users AS target ON target.id = log.target_user_id
            {where_clause}
            """,
            parameters,
        ).fetchone()
        if row is None:
            return 0
        return int(row["count"])

    def _build_audit_filter_clause(
        self,
        *,
        query: str | None = None,
        event_type: str | None = None,
        campaign_slug: str | None = None,
        actor_or_target_user_id: int | None = None,
    ) -> tuple[str, list[Any]]:
        filters: list[str] = []
        parameters: list[Any] = []

        if actor_or_target_user_id is not None:
            filters.append("(log.actor_user_id = ? OR log.target_user_id = ?)")
            parameters.extend((actor_or_target_user_id, actor_or_target_user_id))

        normalized_query = (query or "").strip().lower()
        if normalized_query:
            like_query = f"%{normalized_query}%"
            filters.append(
                """
                (
                    LOWER(log.event_type) LIKE ?
                    OR LOWER(COALESCE(log.campaign_slug, '')) LIKE ?
                    OR LOWER(COALESCE(log.character_slug, '')) LIKE ?
                    OR LOWER(COALESCE(actor.display_name, '')) LIKE ?
                    OR (actor.retired_at IS NULL AND LOWER(COALESCE(actor.email, '')) LIKE ?)
                    OR LOWER(COALESCE(target.display_name, '')) LIKE ?
                    OR (target.retired_at IS NULL AND LOWER(COALESCE(target.email, '')) LIKE ?)
                    OR LOWER(COALESCE(log.metadata_json, '')) LIKE ?
                )
                """
            )
            parameters.extend([like_query] * 8)

        normalized_event_type = (event_type or "").strip()
        if normalized_event_type:
            filters.append("log.event_type = ?")
            parameters.append(normalized_event_type)

        normalized_campaign_slug = (campaign_slug or "").strip()
        if normalized_campaign_slug:
            filters.append("log.campaign_slug = ?")
            parameters.append(normalized_campaign_slug)

        where_clause = f"WHERE {' AND '.join(filters)}" if filters else ""
        return where_clause, parameters

    def _issue_token(
        self,
        table_name: str,
        user_id: int,
        *,
        expires_in: timedelta,
        created_by_user_id: int | None = None,
        commit: bool = True,
    ) -> str:
        raw_token = generate_token()
        now = utcnow()
        connection = get_db()
        connection.execute(
            f"UPDATE {table_name} SET used_at = ? WHERE user_id = ? AND used_at IS NULL",
            (isoformat(now), user_id),
        )
        connection.execute(
            f"""
            INSERT INTO {table_name} (
                user_id,
                token_hash,
                expires_at,
                used_at,
                created_by_user_id,
                created_at
            )
            VALUES (?, ?, ?, NULL, ?, ?)
            """,
            (
                user_id,
                hash_token(raw_token),
                isoformat(now + expires_in),
                created_by_user_id,
                isoformat(now),
            ),
        )
        if commit:
            connection.commit()
        return raw_token

    def _get_valid_token_row(self, table_name: str, raw_token: str) -> sqlite3.Row | None:
        row = get_db().execute(
            f"SELECT * FROM {table_name} WHERE token_hash = ?",
            (hash_token(raw_token),),
        ).fetchone()
        if row is None:
            return None
        used_at = parse_timestamp(row["used_at"])
        expires_at = parse_timestamp(row["expires_at"])
        if used_at is not None or expires_at is None or expires_at <= utcnow():
            return None
        return row

    def _map_user(self, row: sqlite3.Row | None) -> UserAccount | None:
        if row is None:
            return None
        return UserAccount(
            id=int(row["id"]),
            email=str(row["email"]),
            display_name=str(row["display_name"]),
            is_admin=bool(row["is_admin"]),
            status=str(row["status"]),
            password_hash=row["password_hash"],
            auth_version=int(row["auth_version"]),
            created_at=parse_timestamp(row["created_at"]) or utcnow(),
            updated_at=parse_timestamp(row["updated_at"]) or utcnow(),
            retired_at=parse_timestamp(row["retired_at"]) if "retired_at" in row.keys() else None,
        )

    def _map_membership(self, row: sqlite3.Row | None) -> CampaignMembership | None:
        if row is None:
            return None
        return CampaignMembership(
            id=int(row["id"]),
            user_id=int(row["user_id"]),
            campaign_slug=str(row["campaign_slug"]),
            role=str(row["role"]),
            status=str(row["status"]),
            created_at=parse_timestamp(row["created_at"]) or utcnow(),
            updated_at=parse_timestamp(row["updated_at"]) or utcnow(),
        )

    def _map_user_preferences(
        self,
        row: sqlite3.Row | dict[str, Any] | None,
        *,
        user_id: int,
    ) -> UserPreferences:
        if row is None:
            return UserPreferences(
                user_id=user_id,
                theme_key=DEFAULT_THEME_KEY,
                session_chat_order=DEFAULT_SESSION_CHAT_ORDER,
                frontend_mode=DEFAULT_FRONTEND_MODE,
                updated_at=utcnow(),
            )
        row_keys = set(row.keys())
        return UserPreferences(
            user_id=int(row["user_id"]),
            theme_key=normalize_theme_key(row["theme_key"]),
            session_chat_order=normalize_session_chat_order(
                row["session_chat_order"] if "session_chat_order" in row_keys else DEFAULT_SESSION_CHAT_ORDER
            ),
            frontend_mode=normalize_frontend_mode(
                row["frontend_mode"] if "frontend_mode" in row_keys else DEFAULT_FRONTEND_MODE
            ),
            updated_at=parse_timestamp(row["updated_at"]) or utcnow(),
        )

    def _map_assignment(self, row: sqlite3.Row | None) -> CharacterAssignment | None:
        if row is None:
            return None
        return CharacterAssignment(
            id=int(row["id"]),
            user_id=int(row["user_id"]),
            campaign_slug=str(row["campaign_slug"]),
            character_slug=str(row["character_slug"]),
            assignment_type=str(row["assignment_type"]),
            created_at=parse_timestamp(row["created_at"]) or utcnow(),
            updated_at=parse_timestamp(row["updated_at"]) or utcnow(),
        )

    def _map_visibility_setting(self, row: sqlite3.Row | None) -> CampaignVisibilitySetting | None:
        if row is None:
            return None
        return CampaignVisibilitySetting(
            campaign_slug=str(row["campaign_slug"]),
            scope=str(row["scope"]),
            visibility=str(row["visibility"]),
            updated_at=parse_timestamp(row["updated_at"]) or utcnow(),
            updated_by_user_id=int(row["updated_by_user_id"]) if row["updated_by_user_id"] is not None else None,
        )

    def _map_invite_token(self, row: sqlite3.Row) -> InviteTokenRecord:
        return InviteTokenRecord(
            id=int(row["id"]),
            user_id=int(row["user_id"]),
            expires_at=parse_timestamp(row["expires_at"]) or utcnow(),
            used_at=parse_timestamp(row["used_at"]),
            created_by_user_id=int(row["created_by_user_id"]) if row["created_by_user_id"] is not None else None,
            created_at=parse_timestamp(row["created_at"]) or utcnow(),
        )

    def _map_password_reset_token(self, row: sqlite3.Row) -> PasswordResetTokenRecord:
        return PasswordResetTokenRecord(
            id=int(row["id"]),
            user_id=int(row["user_id"]),
            expires_at=parse_timestamp(row["expires_at"]) or utcnow(),
            used_at=parse_timestamp(row["used_at"]),
            created_by_user_id=int(row["created_by_user_id"]) if row["created_by_user_id"] is not None else None,
            created_at=parse_timestamp(row["created_at"]) or utcnow(),
        )

    def _map_session(self, row: sqlite3.Row | None) -> SessionRecord | None:
        if row is None:
            return None
        return SessionRecord(
            id=int(row["id"]),
            user_id=int(row["user_id"]),
            created_at=parse_timestamp(row["created_at"]) or utcnow(),
            last_seen_at=parse_timestamp(row["last_seen_at"]) or utcnow(),
            expires_at=parse_timestamp(row["expires_at"]) or utcnow(),
            revoked_at=parse_timestamp(row["revoked_at"]),
            user_agent=row["user_agent"],
            ip_address=row["ip_address"],
        )

    def _map_api_token(self, row: sqlite3.Row | None) -> ApiTokenRecord | None:
        if row is None:
            return None
        return ApiTokenRecord(
            id=int(row["id"]),
            user_id=int(row["user_id"]),
            label=str(row["label"]),
            created_at=parse_timestamp(row["created_at"]) or utcnow(),
            last_used_at=parse_timestamp(row["last_used_at"]) or utcnow(),
            expires_at=parse_timestamp(row["expires_at"]),
            revoked_at=parse_timestamp(row["revoked_at"]),
            created_by_user_id=int(row["created_by_user_id"]) if row["created_by_user_id"] is not None else None,
        )

    def _map_audit_event(self, row: sqlite3.Row) -> AuditEventRecord:
        return AuditEventRecord(
            id=int(row["id"]),
            actor_user_id=int(row["actor_user_id"]) if row["actor_user_id"] is not None else None,
            target_user_id=int(row["target_user_id"]) if row["target_user_id"] is not None else None,
            campaign_slug=str(row["campaign_slug"]) if row["campaign_slug"] is not None else None,
            character_slug=str(row["character_slug"]) if row["character_slug"] is not None else None,
            event_type=str(row["event_type"]),
            metadata=self._load_audit_metadata(row["metadata_json"]),
            created_at=parse_timestamp(row["created_at"]) or utcnow(),
            actor_display_name=str(row["actor_display_name"]) if row["actor_display_name"] is not None else None,
            actor_email=str(row["actor_email"]) if row["actor_email"] is not None else None,
            target_display_name=str(row["target_display_name"]) if row["target_display_name"] is not None else None,
            target_email=str(row["target_email"]) if row["target_email"] is not None else None,
        )

    def _load_audit_metadata(self, raw_value: str | None) -> dict[str, Any]:
        if not raw_value:
            return {}
        try:
            parsed = json.loads(raw_value)
        except json.JSONDecodeError:
            return {}
        if not isinstance(parsed, dict):
            return {}
        sanitized = self._sanitize_audit_metadata(parsed)
        return {str(key): value for key, value in sanitized.items()}

    def _sanitize_audit_metadata(self, metadata: dict[str, Any]) -> dict[str, Any]:
        sanitized = sanitize_audit_metadata(metadata)
        return {str(key): value for key, value in sanitized.items()}
