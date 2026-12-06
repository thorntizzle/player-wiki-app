from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import yaml

from .campaign_dm_content_store import CampaignDMContentStore
from .db import get_db
from .input_limits import MAX_MARKDOWN_BYTES
from .dm_content_models import (
    CampaignDMConditionDefinitionRecord,
    CampaignDMStatblockLibraryEntry,
    CampaignDMStatblockRecord,
)
from .repository import normalize_lookup, parse_frontmatter
from .rich_text import sanitize_rich_markdown

ALLOWED_DM_CONTENT_MARKDOWN_EXTENSIONS = {".markdown", ".md"}
STATBLOCK_TITLE_HEADING_PATTERN = re.compile(r"^\s{0,3}#\s+(?P<title>.*?)\s*#*\s*$")
STATBLOCK_NAME_LINE_PATTERN = re.compile(r"(?im)^\s*Name\s*:\s*(?P<value>.+?)\s*$")
STATBLOCK_ARMOR_CLASS_PATTERN = re.compile(r"(?im)^\s*\*{0,2}Armor Class\*{0,2}\s*:?\s*(?P<value>\d+)\b")
STATBLOCK_HIT_POINTS_PATTERN = re.compile(r"(?im)^\s*\*{0,2}Hit Points\*{0,2}\s*:?\s*(?P<value>\d+)\b")
STATBLOCK_SPEED_PATTERN = re.compile(r"(?im)^\s*\*{0,2}Speed\*{0,2}\s*:?\s*(?P<value>.+?)\s*$")
STATBLOCK_DEX_MODIFIER_PATTERN = re.compile(r"(?im)\bDEX\s+\d+\s+\((?P<value>[+-]\d+)\)")
STATBLOCK_MOVEMENT_VALUE_PATTERN = re.compile(r"(?P<distance>\d+)")


class CampaignDMContentValidationError(ValueError):
    pass


class ConditionEditConflictError(CampaignDMContentValidationError):
    """The saved Condition changed since the browser opened its editor."""


class StatblockEditConflictError(CampaignDMContentValidationError):
    """The saved statblock is missing or differs from the reviewed version."""


@dataclass(slots=True)
class DMStatblockUpload:
    title: str
    body_markdown: str
    source_filename: str
    subsection: str
    armor_class: int | None
    max_hp: int
    speed_text: str
    movement_total: int
    initiative_bonus: int


def format_statblock_initiative_bonus(value: int) -> str:
    return f"+{value}" if value > 0 else str(value)


def extract_statblock_dexterity_modifier(markdown_text: str, *, fallback: int = 0) -> int:
    dex_match = STATBLOCK_DEX_MODIFIER_PATTERN.search(markdown_text or "")
    if dex_match is None:
        return fallback
    try:
        return int(dex_match.group("value"))
    except (TypeError, ValueError):
        return fallback


def build_statblock_parser_feedback(statblock: CampaignDMStatblockRecord) -> dict[str, object]:
    armor_class_label = (
        f"AC {statblock.armor_class}"
        if statblock.armor_class is not None
        else "AC not parsed"
    )
    movement_label = (
        f"{statblock.movement_total} ft. movement"
        if statblock.movement_total > 0
        else "movement not parsed"
    )
    initiative_label = format_statblock_initiative_bonus(statblock.initiative_bonus)
    return {
        "armor_class": statblock.armor_class,
        "max_hp": statblock.max_hp,
        "speed_text": statblock.speed_text,
        "movement_total": statblock.movement_total,
        "initiative_bonus": statblock.initiative_bonus,
        "summary": (
            "Parsed combat fields: "
            f"{armor_class_label}, HP {statblock.max_hp}, "
            f"Speed {statblock.speed_text} ({movement_label}), "
            f"Init {initiative_label}."
        ),
    }


def extract_statblock_title_heading(markdown_text: str) -> tuple[str, str]:
    lines = markdown_text.replace("\r\n", "\n").split("\n")
    line_index = 0
    while line_index < len(lines) and not lines[line_index].strip():
        line_index += 1

    if line_index >= len(lines):
        return "", markdown_text.strip()

    match = STATBLOCK_TITLE_HEADING_PATTERN.match(lines[line_index])
    if match is None:
        return "", markdown_text.strip()

    title = match.group("title").strip()
    if not title:
        return "", markdown_text.strip()

    body_lines = lines[line_index + 1 :]
    while body_lines and not body_lines[0].strip():
        body_lines.pop(0)
    return title, "\n".join(body_lines).strip()


def fallback_title_from_filename(filename: str) -> str:
    stem = Path(filename or "").stem.strip()
    if stem.lower().endswith(" statblock"):
        stem = stem[:-10].strip()
    return stem


def is_generic_statblock_heading(value: str) -> bool:
    return "statblock" in normalize_lookup(value)


class CampaignDMContentService:
    def __init__(self, store: CampaignDMContentStore) -> None:
        self.store = store

    def count_statblocks(self, campaign_slug: str) -> int:
        return self.store.count_statblocks(campaign_slug)

    def list_statblocks(self, campaign_slug: str) -> list[CampaignDMStatblockRecord]:
        return self.store.list_statblocks(campaign_slug)

    def list_statblock_summaries(self, campaign_slug: str, *, query: str = "") -> list[dict]:
        return self.store.list_statblock_summaries(campaign_slug, query=query)

    def list_statblock_library(self, campaign_slug: str) -> list[CampaignDMStatblockLibraryEntry]:
        return self.store.list_statblock_library(campaign_slug)


    def get_statblock(self, campaign_slug: str, statblock_id: int) -> CampaignDMStatblockRecord | None:
        return self.store.get_statblock(campaign_slug, statblock_id)

    def get_statblock_dexterity_modifier(self, statblock: CampaignDMStatblockRecord) -> int:
        return extract_statblock_dexterity_modifier(
            statblock.body_markdown,
            fallback=statblock.initiative_bonus,
        )

    def create_statblock(
        self,
        campaign_slug: str,
        *,
        filename: str,
        data_blob: bytes,
        subsection: str = "",
        created_by_user_id: int | None = None,
    ) -> CampaignDMStatblockRecord:
        upload = self.parse_statblock_markdown_upload(
            filename=filename,
            data_blob=data_blob,
            subsection_hint=subsection or None,
        )
        return self.store.create_statblock(
            campaign_slug,
            title=upload.title,
            body_markdown=upload.body_markdown,
            source_filename=upload.source_filename,
            subsection=upload.subsection,
            armor_class=upload.armor_class,
            max_hp=upload.max_hp,
            speed_text=upload.speed_text,
            movement_total=upload.movement_total,
            initiative_bonus=upload.initiative_bonus,
            created_by_user_id=created_by_user_id,
        )

    def update_statblock(
        self,
        campaign_slug: str,
        statblock_id: int,
        *,
        body_markdown: str | None = None,
        subsection: str | None = None,
        expected_edit_token: str | None = None,
        updated_by_user_id: int | None = None,
    ) -> CampaignDMStatblockRecord:
        existing = self.store.get_statblock(campaign_slug, statblock_id)
        if existing is None:
            raise StatblockEditConflictError("That statblock could not be found.")

        # Saved parser outputs include upload frontmatter that was not retained
        # in the displayed body. An unchanged textarea is a subsection edit.
        replace_body = body_markdown is not None and (
            expected_edit_token is None
            or body_markdown.replace("\r\n", "\n").strip()
            != existing.body_markdown.replace("\r\n", "\n").strip()
        )
        # The browser always sends an edit token. Older forms can still submit
        # a grouping change when their echoed body matches the saved text.
        if expected_edit_token is not None and (
            (expected_edit_token and expected_edit_token != existing.edit_token)
            or (not expected_edit_token and (body_markdown is None or replace_body))
        ):
            raise StatblockEditConflictError("That statblock changed. Reload it before saving.")
        next_subsection = existing.subsection if subsection is None else self._normalize_statblock_subsection(subsection)
        source = existing
        if replace_body:
            source_filename = existing.source_filename
            if Path(source_filename or "").suffix.lower() not in ALLOWED_DM_CONTENT_MARKDOWN_EXTENSIONS:
                source_filename = f"{existing.title or 'statblock'}.md"
            source = self.parse_statblock_markdown_upload(
                filename=source_filename,
                data_blob=body_markdown.encode("utf-8"),
                subsection_hint=next_subsection,
                fallback_title_hint=existing.title,
            )
        if source is existing and next_subsection == existing.subsection:
            return existing

        # Parse outside the writer reservation, then check the actual prior
        # fields under the lock. Updated timestamps have one-second precision.
        with get_db() as connection:
            connection.execute("BEGIN IMMEDIATE")
            if self.store.get_statblock(campaign_slug, statblock_id) != existing:
                raise StatblockEditConflictError("That statblock changed. Reload it before saving.")
            return self.store.update_statblock(
                campaign_slug,
                statblock_id,
                title=source.title,
                body_markdown=source.body_markdown,
                subsection=next_subsection,
                armor_class=source.armor_class,
                max_hp=source.max_hp,
                speed_text=source.speed_text,
                movement_total=source.movement_total,
                initiative_bonus=source.initiative_bonus,
                updated_by_user_id=updated_by_user_id,
                commit=False,
            )

    def delete_statblock(self, campaign_slug: str, statblock_id: int) -> CampaignDMStatblockRecord:
        statblock = self.store.delete_statblock(campaign_slug, statblock_id)
        if statblock is None:
            raise CampaignDMContentValidationError("That statblock could not be found.")
        return statblock

    def count_condition_definitions(self, campaign_slug: str) -> int:
        return self.store.count_condition_definitions(campaign_slug)

    def list_condition_definitions(self, campaign_slug: str) -> list[CampaignDMConditionDefinitionRecord]:
        return self.store.list_condition_definitions(campaign_slug)

    def get_condition_definition(self, campaign_slug: str, condition_definition_id: int) -> CampaignDMConditionDefinitionRecord | None:
        return self.store.get_condition_definition(campaign_slug, condition_definition_id)

    def create_condition_definition(
        self,
        campaign_slug: str,
        *,
        name: str,
        description_markdown: str = "",
        created_by_user_id: int | None = None,
    ) -> CampaignDMConditionDefinitionRecord:
        normalized_name = str(name or "").strip()
        if not normalized_name:
            raise CampaignDMContentValidationError("Condition name is required.")
        if len(normalized_name) > 80:
            raise CampaignDMContentValidationError("Condition names must stay under 80 characters.")

        normalized_description = sanitize_rich_markdown(description_markdown).strip()
        if len(normalized_description) > 4_000:
            raise CampaignDMContentValidationError("Condition descriptions must stay under 4,000 characters.")

        connection = get_db()
        connection.execute("BEGIN IMMEDIATE")
        with connection:
            self._require_unique_condition_name(campaign_slug, normalized_name)
            return self.store.create_condition_definition(
                campaign_slug,
                name=normalized_name,
                description_markdown=normalized_description,
                created_by_user_id=created_by_user_id,
                commit=False,
            )

    def update_condition_definition(
        self,
        campaign_slug: str,
        condition_definition_id: int,
        *,
        name: str | None = None,
        description_markdown: str | None = None,
        expected_edit_token: str | None = None,
        updated_by_user_id: int | None = None,
    ) -> CampaignDMConditionDefinitionRecord:
        submitted_name = None if name is None else str(name or "").strip()
        submitted_description = (
            None if description_markdown is None else sanitize_rich_markdown(description_markdown).strip()
        )

        connection = get_db()
        connection.execute("BEGIN IMMEDIATE")
        with connection:
            # Omitted fields must come from the same write snapshot as the name check.
            existing = self.store.get_condition_definition(campaign_slug, condition_definition_id)
            if existing is None:
                if expected_edit_token is not None:
                    raise ConditionEditConflictError("That custom Condition is no longer available.")
                raise CampaignDMContentValidationError("That custom condition could not be found.")
            if expected_edit_token is not None and expected_edit_token != existing.edit_token:
                raise ConditionEditConflictError("The saved Condition changed after you opened this editor.")

            normalized_name = existing.name if submitted_name is None else submitted_name
            if not normalized_name:
                raise CampaignDMContentValidationError("Condition name is required.")
            if len(normalized_name) > 80:
                raise CampaignDMContentValidationError("Condition names must stay under 80 characters.")

            normalized_description = (
                existing.description_markdown if submitted_description is None else submitted_description
            )
            if len(normalized_description) > 4_000:
                raise CampaignDMContentValidationError("Condition descriptions must stay under 4,000 characters.")

            self._require_unique_condition_name(
                campaign_slug, normalized_name, except_id=condition_definition_id,
            )
            return self.store.update_condition_definition(
                campaign_slug,
                condition_definition_id,
                name=normalized_name,
                description_markdown=normalized_description,
                previous_updated_at=existing.updated_at,
                updated_by_user_id=updated_by_user_id,
                commit=False,
            )

    def _require_unique_condition_name(
        self, campaign_slug: str, name: str, *, except_id: int | None = None,
    ) -> None:
        """Check normalized custom names while the authoring write is reserved."""
        lookup = normalize_lookup(name)
        if any(
            condition_id != except_id and normalize_lookup(existing_name) == lookup
            for condition_id, existing_name in self.store.list_condition_names(campaign_slug)
        ):
            raise CampaignDMContentValidationError("A custom condition with that name already exists.")

    def delete_condition_definition(
        self,
        campaign_slug: str,
        condition_definition_id: int,
    ) -> CampaignDMConditionDefinitionRecord:
        condition_definition = self.store.delete_condition_definition(campaign_slug, condition_definition_id)
        if condition_definition is None:
            raise CampaignDMContentValidationError("That custom condition could not be found.")
        return condition_definition

    def parse_statblock_markdown_upload(
        self,
        *,
        filename: str,
        data_blob: bytes,
        subsection_hint: str | None = None,
        fallback_title_hint: str = "",
    ) -> DMStatblockUpload:
        normalized_filename = Path(filename or "").name.strip()
        if not normalized_filename:
            raise CampaignDMContentValidationError("Choose a markdown statblock file before uploading.")

        extension = Path(normalized_filename).suffix.lower()
        if extension not in ALLOWED_DM_CONTENT_MARKDOWN_EXTENSIONS:
            raise CampaignDMContentValidationError(
                "DM Content statblock uploads must use .md or .markdown files."
            )

        if len(data_blob) > MAX_MARKDOWN_BYTES:
            raise CampaignDMContentValidationError("DM Content statblock files must stay under 1 MB.")
        if not data_blob:
            raise CampaignDMContentValidationError("Uploaded statblock files cannot be empty.")

        try:
            raw_text = data_blob.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise CampaignDMContentValidationError("Uploaded statblock files must be valid UTF-8 text.") from exc

        try:
            metadata, body_markdown = parse_frontmatter(raw_text)
        except yaml.YAMLError as exc:
            raise CampaignDMContentValidationError("Uploaded statblock frontmatter must be valid YAML.") from exc

        if not isinstance(metadata, dict):
            raise CampaignDMContentValidationError("Uploaded statblock frontmatter must be a YAML object.")

        normalized_body = sanitize_rich_markdown(body_markdown).strip()
        metadata_title = str(metadata.get("title") or metadata.get("name") or "").strip()
        heading_title, body_without_heading = extract_statblock_title_heading(normalized_body)
        if heading_title and is_generic_statblock_heading(heading_title):
            heading_title = ""
        elif heading_title:
            normalized_body = body_without_heading

        name_line_match = STATBLOCK_NAME_LINE_PATTERN.search(normalized_body)
        name_line_title = str(name_line_match.group("value")).strip() if name_line_match is not None else ""
        fallback_title = str(fallback_title_hint or "").strip() or fallback_title_from_filename(normalized_filename)
        normalized_title = metadata_title or heading_title or name_line_title or fallback_title
        if not normalized_title:
            raise CampaignDMContentValidationError("The uploaded statblock needs a name or title.")

        if subsection_hint is None:
            subsection_hint = metadata.get("subsection") or metadata.get("group") or metadata.get("section")
        normalized_subsection = self._normalize_statblock_subsection(subsection_hint)

        armor_class = self._parse_optional_int(metadata.get("armor_class") or metadata.get("ac"))
        if armor_class is None:
            armor_class = self._search_int(STATBLOCK_ARMOR_CLASS_PATTERN, normalized_body)

        max_hp = self._parse_optional_int(metadata.get("max_hp") or metadata.get("hp"))
        if max_hp is None:
            max_hp = self._search_int(STATBLOCK_HIT_POINTS_PATTERN, normalized_body)
        if max_hp is None:
            raise CampaignDMContentValidationError("The uploaded statblock needs a Hit Points value.")

        speed_text = str(metadata.get("speed") or "").strip()
        if not speed_text:
            speed_match = STATBLOCK_SPEED_PATTERN.search(normalized_body)
            speed_text = str(speed_match.group("value")).strip() if speed_match is not None else ""
        if not speed_text:
            raise CampaignDMContentValidationError("The uploaded statblock needs a Speed value.")

        movement_total = self._parse_movement_total(speed_text)
        if movement_total < 0:
            raise CampaignDMContentValidationError("The uploaded statblock has an invalid Speed value.")

        initiative_bonus = self._parse_optional_int(metadata.get("initiative_bonus") or metadata.get("initiative"))
        if initiative_bonus is None:
            initiative_bonus = extract_statblock_dexterity_modifier(normalized_body)

        return DMStatblockUpload(
            title=normalized_title,
            body_markdown=normalized_body,
            source_filename=normalized_filename,
            subsection=normalized_subsection,
            armor_class=armor_class,
            max_hp=max_hp,
            speed_text=speed_text,
            movement_total=movement_total,
            initiative_bonus=initiative_bonus,
        )

    def _search_int(self, pattern: re.Pattern[str], value: str) -> int | None:
        match = pattern.search(value or "")
        if match is None:
            return None
        return int(match.group("value"))

    def _parse_optional_int(self, value) -> int | None:
        normalized = str(value or "").strip()
        if not normalized:
            return None
        match = re.search(r"-?\d+", normalized)
        if match is None:
            return None
        return int(match.group(0))

    def _parse_movement_total(self, value: str) -> int:
        distances = [int(match.group("distance")) for match in STATBLOCK_MOVEMENT_VALUE_PATTERN.finditer(value or "")]
        if not distances:
            return 0
        return max(distances)

    def _normalize_statblock_subsection(self, value: object) -> str:
        normalized = str(value or "").strip()
        if len(normalized) > 80:
            raise CampaignDMContentValidationError(
                "Statblock subsection labels must stay under 80 characters."
            )
        return normalized
