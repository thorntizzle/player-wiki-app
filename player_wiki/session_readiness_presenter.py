from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from .session_presenter import format_session_timestamp


READINESS_STATES = (
    "ready",
    "needs review",
    "not configured",
    "unavailable",
    "not applicable",
)


@dataclass(frozen=True, slots=True)
class SessionReadinessRow:
    slug: str
    title: str
    state: str
    detail: str
    action: str
    href: str
    state_label: str = ""
    secondary_link: tuple[str, str] | None = None

    def __post_init__(self) -> None:
        if self.state not in READINESS_STATES:
            raise ValueError("Invalid Session readiness state.")


def present_bounded_count(value: int) -> str:
    count = max(0, int(value))
    if count == 0:
        return "0"
    if count == 1:
        return "1"
    if count >= 26:
        return "25+"
    return "2-25"


def present_active_session(
    started_at: datetime | None,
    *,
    href: str,
) -> SessionReadinessRow:
    return SessionReadinessRow(
        slug="active-session",
        title="Active Session",
        state="ready" if started_at is not None else "not configured",
        detail=f"Started {format_session_timestamp(started_at)}." if started_at is not None else "",
        action="Open session controls",
        href=href,
        state_label="Chat open" if started_at is not None else "Chat closed",
    )


def present_session_characters(
    *,
    available_count: int,
    valid_assignment_count: int,
    has_dangling_assignments: bool,
    href: str,
) -> SessionReadinessRow:
    available = max(0, int(available_count))
    valid = max(0, int(valid_assignment_count))
    if has_dangling_assignments or (available > 0 and valid == 0):
        state = "needs review"
        state_label = "Character assignments need review"
    elif valid > 0:
        state = "ready"
        state_label = "Characters assigned"
    else:
        state = "not configured"
        state_label = "No Characters available"
    detail = f"Available Characters: {available}. Valid assignments: {valid}."
    return SessionReadinessRow(
        slug="session-characters",
        title="Session Characters",
        state=state,
        detail=detail,
        action="Open Play Character",
        href=href,
        state_label=state_label,
    )


def present_session_content(
    *,
    staged_count: int,
    revealed_count: int,
    staged_href: str,
    revealed_href: str,
) -> SessionReadinessRow:
    has_revealed = int(revealed_count) > 0
    staged_link = ("Open Staged handouts", staged_href)
    if has_revealed:
        state = "needs review"
        state_label = "Revealed handouts need review"
    elif int(staged_count) > 0:
        state = "ready"
        state_label = "Handouts staged"
    else:
        state = "not configured"
        state_label = "No handouts yet"
    return SessionReadinessRow(
        slug="session-content",
        title="Session content",
        state=state,
        detail=(
            f"Staged: {present_bounded_count(staged_count)}. "
            f"Revealed: {present_bounded_count(revealed_count)}."
        ),
        action="Review revealed handouts" if has_revealed else staged_link[0],
        href=revealed_href if has_revealed else staged_href,
        state_label=state_label,
        secondary_link=staged_link if has_revealed else None,
    )


def present_source_health(*, report_state: str, complete: bool, href: str) -> SessionReadinessRow:
    normalized = str(report_state or "").strip()
    if normalized == "healthy" and complete:
        state = "ready"
        state_label = "Source checks passed"
    elif normalized in {"findings", "partial", "report_stale"} or (
        normalized == "healthy" and not complete
    ):
        state = "needs review"
        state_label = "Source checks need review"
    elif normalized == "empty":
        state = "not applicable"
        state_label = "No sources to check"
    else:
        state = "unavailable"
        state_label = "Source checks unavailable"
    return SessionReadinessRow(
        slug="source-health",
        title="Source Health",
        state=state,
        detail="",
        action="Review source issues" if state == "needs review" else "Open Source Health",
        href=href,
        state_label=state_label,
    )


def present_encounter_presets(*, count: int, supported: bool, href: str) -> SessionReadinessRow:
    if not supported:
        state = "not applicable"
        state_label = "Combat is unavailable for this campaign"
        detail = ""
    else:
        parsed_count = max(0, int(count))
        state = "ready" if parsed_count > 0 else "not configured"
        state_label = "Encounter presets available" if parsed_count > 0 else "No encounter presets yet"
        detail = f"Saved presets: {present_bounded_count(parsed_count)}."
    return SessionReadinessRow(
        slug="encounter-presets",
        title="Encounter Presets",
        state=state,
        detail=detail,
        action="Open saved encounters",
        href=href,
        state_label=state_label,
    )


def unavailable_row(*, slug: str, title: str, action: str, href: str,
                    secondary_link: tuple[str, str] | None = None) -> SessionReadinessRow:
    return SessionReadinessRow(
        slug=slug,
        title=title,
        state="unavailable",
        detail="This check could not be completed.",
        action=action,
        href=href,
        secondary_link=secondary_link,
    )
