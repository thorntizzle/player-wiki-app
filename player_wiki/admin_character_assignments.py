from __future__ import annotations

from collections.abc import Callable
from contextlib import contextmanager

from .auth import get_campaign_access_facts, get_current_admin_account, get_current_user
from .auth_store import AuthStore, CharacterAssignment, UserAccount
from .campaign_page_refresh import StaleCampaignRefreshPlan
from .character_models import CharacterRecord
from .character_repository import CharacterRepository, campaign_character_config_from_settings
from .committed_publication import active
from .db import get_db
from .repository import CampaignConfig, load_campaign_config
from .system_policy import normalize_system_code, supports_character_controls_routes


class AccountAssignmentValidationError(ValueError):
    pass


class AccountAssignmentTransferConflict(AccountAssignmentValidationError):
    pass


class AccountAssignmentTransferRequired(Exception):
    def __init__(
        self, assignment: CharacterAssignment, owner_name: str, character_name: str, campaign_title: str,
    ) -> None:
        self.assignment = assignment
        self.owner_name = owner_name
        self.character_name = character_name
        self.campaign_title = campaign_title


def assignment_transfer_key(assignment: CharacterAssignment) -> tuple[int, int, str]:
    return assignment.id, assignment.user_id, assignment.updated_at.isoformat()


class AccountAssignmentDenied(Exception):
    pass


class AccountAssignmentTargetMissing(Exception):
    pass


class ControlsAssignmentTargetUnavailable(Exception):
    pass


@contextmanager
def _assignment_writer(store: AuthStore):
    connection = get_db()
    if connection.in_transaction:
        raise RuntimeError("Character assignment requires its own transaction.")
    with connection:
        connection.execute("BEGIN IMMEDIATE")
        actor = get_current_admin_account(get_current_user(), store)
        if actor is None:
            raise AccountAssignmentDenied()
        yield actor


def _audit_assignment(
    store: AuthStore,
    actor: UserAccount,
    assignment: CharacterAssignment,
    *,
    source: str,
    remove: bool,
    previous: CharacterAssignment | None = None,
) -> None:
    metadata: dict[str, str | int | None] = {
        "source": source,
        "assignment_type": assignment.assignment_type,
    }
    if not remove:
        metadata["previous_user_id"] = previous.user_id if previous is not None else None
    store.insert_audit_event(
        event_type="character_assignment_removed" if remove else "character_assignment_created",
        actor_user_id=actor.id,
        target_user_id=assignment.user_id,
        campaign_slug=assignment.campaign_slug,
        character_slug=assignment.character_slug,
        metadata=metadata,
    )


def require_visible_controls_assignment_target(
    characters: CharacterRepository, campaign, character_slug: str,
) -> None:
    if (campaign is None or not supports_character_controls_routes(campaign.system)
            or not characters.has_visible_character_for_assignment(campaign.slug, character_slug)):
        raise ControlsAssignmentTargetUnavailable()


def _legacy_controls_config(characters: CharacterRepository, campaign_slug: str) -> CampaignConfig:
    # Legacy Wiki refresh needs a different writer. The assignment needs
    # only the config evidence and the visible Character.
    root = characters.campaigns_dir.resolve()
    config_path = root / campaign_slug / "campaign.yaml"
    if root not in config_path.parents or config_path.resolve() != config_path:
        raise ControlsAssignmentTargetUnavailable()
    try:
        spec = load_campaign_config(config_path)
    except (FileNotFoundError, StaleCampaignRefreshPlan):
        raise ControlsAssignmentTargetUnavailable() from None
    if spec.slug != campaign_slug or spec.witnesses[-1].resolved != config_path:
        raise ControlsAssignmentTargetUnavailable()
    return spec


def change_controls_character_assignment(
    store: AuthStore,
    characters: CharacterRepository,
    campaign_slug: str,
    character_slug: str,
    *,
    target_user_id: int | None,
    source: str,
) -> tuple[CharacterRecord, str]:
    """Change ownership through Character Controls with its matching audit."""
    with _assignment_writer(store) as actor:
        legacy = character_config = None
        if active():
            campaign = get_campaign_access_facts(campaign_slug)
            system = campaign.system if campaign is not None else None
        else:
            legacy = _legacy_controls_config(characters, campaign_slug)
            system = normalize_system_code(legacy.config.get("system"))
            character_config = campaign_character_config_from_settings(
                legacy.config_path, campaign_slug, legacy.config,
            )
        if system is None or not supports_character_controls_routes(system):
            raise ControlsAssignmentTargetUnavailable()
        if character_config is None:
            record = characters.get_visible_character(
                campaign_slug, character_slug, commit_initial_state=False,
            )
        else:
            record = characters.load_visible_legacy_character_for_assignment(character_config, character_slug)
        if record is None:
            raise ControlsAssignmentTargetUnavailable()

        if target_user_id is None:
            assignment = store.delete_character_assignment(campaign_slug, character_slug, commit=False)
            if assignment is None:
                raise AccountAssignmentValidationError(
                    "That character does not currently have an assigned player."
                )
            _audit_assignment(store, actor, assignment, source=source, remove=True)
            message = f"Cleared assignment for {character_slug}."
        else:
            user = store.get_user_by_id(target_user_id)
            if user is None or not user.is_active:
                raise AccountAssignmentValidationError("Choose an active player account to assign.")
            membership = store.get_membership(user.id, campaign_slug)
            if membership is None or membership.role != "player":
                raise AccountAssignmentValidationError(
                    "Character owners must have an active player membership in that campaign."
                )
            previous = store.get_character_assignment(campaign_slug, character_slug)
            assignment = store.upsert_character_assignment(user.id, campaign_slug, character_slug, commit=False)
            _audit_assignment(store, actor, assignment, source=source, remove=False, previous=previous)
            message = f"Assigned {character_slug} to {user.email}."

        if character_config is not None:
            # Both Character reads use the config accepted by this writer.
            # Verify that pair, state, and campaign config before commit.
            if (characters.load_visible_legacy_character_for_assignment(character_config, character_slug) != record
                    or _legacy_controls_config(characters, campaign_slug) != legacy):
                raise ControlsAssignmentTargetUnavailable()
    return record, message


def change_account_character_assignment(
    store: AuthStore,
    characters: CharacterRepository,
    user_id: int,
    campaign_slug: str,
    character_slug: str,
    *,
    remove: bool,
    load_campaign_title: Callable[[], str],
    require_transfer_review: bool = False,
    reviewed_assignment: tuple[int, int, str] | None = None,
) -> tuple[UserAccount, str, str]:
    """Save account-admin ownership and its audit under the same SQLite writer."""
    if not remove and not characters.has_visible_character_for_assignment(campaign_slug, character_slug):
        raise AccountAssignmentValidationError("Choose a valid visible character.")
    # Legacy title lookup can refresh the Wiki, so run it only after selection
    # validation and before reserving the assignment writer.
    campaign_title = load_campaign_title()

    with _assignment_writer(store) as actor:
        user = store.get_user_by_id(user_id)
        if user is None:
            raise AccountAssignmentTargetMissing()
        # Ordinary legacy reads may initialize missing state. Here any
        # initialization must join the assignment writer and its rollback.
        visible = characters.get_visible_character(campaign_slug, character_slug, commit_initial_state=False)
        if not remove and visible is None:
            raise AccountAssignmentValidationError("Choose a valid visible character.")
        character_label = visible.definition.name if visible is not None else character_slug
        previous = store.get_character_assignment(campaign_slug, character_slug)

        if remove:
            if previous is None or previous.user_id != user.id:
                raise AccountAssignmentValidationError("Choose a valid character assignment to remove.")
            assignment = store.delete_character_assignment(campaign_slug, character_slug, commit=False)
            if assignment is None:
                raise AccountAssignmentValidationError("That character assignment no longer exists.")
        else:
            membership = store.get_membership(user.id, campaign_slug)
            if membership is None or membership.role != "player":
                raise AccountAssignmentValidationError(
                    "Character owners must have an active player membership in that campaign."
                )
            if require_transfer_review:
                if reviewed_assignment is not None:
                    if previous is None or assignment_transfer_key(previous) != reviewed_assignment:
                        raise AccountAssignmentTransferConflict(
                            "Character ownership changed. Review the current owner before confirming a transfer."
                        )
                elif previous is not None and previous.user_id != user.id:
                    owner = store.get_user_by_id(previous.user_id)
                    raise AccountAssignmentTransferRequired(
                        previous, owner.display_name if owner else "Assigned account",
                        character_label, campaign_title,
                    )
            assignment = store.upsert_character_assignment(user.id, campaign_slug, character_slug, commit=False)
        _audit_assignment(
            store, actor, assignment, source="admin_screen", remove=remove, previous=previous,
        )
    return user, character_label, campaign_title
