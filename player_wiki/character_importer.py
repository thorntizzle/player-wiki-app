from __future__ import annotations

import argparse
from collections.abc import Iterator
from contextlib import closing
from copy import deepcopy
import fnmatch
import re
import sqlite3
from dataclasses import dataclass, replace
from hashlib import file_digest, sha1, sha256
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from typing import Any

import yaml

from .auth_store import isoformat, utcnow
from .character_builder import (
    _extract_campaign_page_ref,
    _merge_name_candidates,
    _normalize_explicit_link_identity,
    _normalize_page_ref_payload,
    _resolve_native_character_level,
    _spell_payload_key,
    NATIVE_PROGRESSION_FEATURE_SOURCE_KIND,
    normalize_definition_to_native_model,
)
from .character_markdown_format import is_presentation_markdown
from .character_models import CharacterDefinition, CharacterImportMetadata
from .character_path_safety import (
    CharacterPathSafetyError,
    resolve_character_path,
    validate_character_slug,
)
from .character_profile import ensure_profile_class_rows, sync_profile_class_summary
from .character_repository import (
    CampaignCharacterConfig,
    load_campaign_character_config,
    load_campaign_character_file_config,
)
from .character_service import build_initial_state, merge_state_with_definition
from .db import get_db, init_database
from .file_publication import atomic_write_text
from .repository import slugify
from .rich_text import (
    _normalize_markdown_for_block_classification,
    _python_markdown_fenced_spans,
    sanitize_selected_markdown_fields,
)

PARSER_VERSION = "2026-12-02.1"
CHARACTER_DEFINITION_RICH_MARKDOWN_FIELDS = frozenset(
    {
        "additional_notes_markdown",
        "allies_and_organizations_markdown",
        "background_markdown",
        "biography_markdown",
        "body_markdown",
        "description_markdown",
        "personality_markdown",
        "physical_description_markdown",
        "player_notes_markdown",
    }
)
REST_TRACKER_PATTERN = re.compile(
    r"^(?P<label>.+?)\s*[-:]\s*(?P<value>\d+)\s*/\s*(?P<reset>Long Rest|Short Rest|Daily|Other|Manual|Never)\b",
    re.IGNORECASE,
)
PROGRESS_PATTERN = re.compile(
    r"^(?P<label>.+?)\s+(?P<current>\d+)\s*/\s*(?P<max>\d+)\b",
    re.IGNORECASE,
)
SOURCE_ID_PATTERN = re.compile(
    r"^(?P<source_id>(?=[A-Za-z0-9']*[A-Z].*[A-Z])[A-Za-z][A-Za-z0-9']{1,9})(?:\s+(?P<page>\d+(?:-\d+)?))?$"
)
ANONYMOUS_ACTION_COST_PATTERN = re.compile(
    r"^(?P<value>\d+)\s*/\s*(?P<reset>Long Rest|Short Rest|Daily|Other|Manual|Never)\s*-\s*"
    r"(?:(?P<count>\d+)\s+)?(?P<activation>Bonus Action|Action|Reaction|Special)$",
    re.IGNORECASE,
)
NAMED_ACTION_COST_PATTERN = re.compile(
    r"^(?P<label>.+?)\s*[:\-]\s*(?:(?P<count>\d+)\s+)?(?P<activation>Bonus Action|Action|Reaction|Special)$",
    re.IGNORECASE,
)
ACTION_SECTION_ACTIVATION_HINTS = {
    "actions": "action",
    "bonus actions": "bonus_action",
    "reactions": "reaction",
}
GENERIC_ACTION_BLOCK_TITLES = {"standard actions"}
GENERIC_FOLLOWUP_SUFFIXES = {"attack", "action", "bonus action", "reaction", "special"}
STANDALONE_METADATA_TITLES = {"action", "bonus action", "reaction", "special"}
DETACHED_METADATA_VALUE_PATTERN = re.compile(
    r"^(?:(?:\d+\s+)?(?:bonus action|bonus actions|reaction|reactions|special)|"
    r"\d+\s+(?:action|actions|minute|minutes|hour|hours|day|days))$",
    re.IGNORECASE,
)
ABILITY_CHOICE_FEATURE_NAMES = {
    "strength",
    "dexterity",
    "constitution",
    "intelligence",
    "wisdom",
    "charisma",
}
NATIVE_MANAGED_CUSTOM_FEATURE_CATEGORY = "custom_feature"
NATIVE_MANAGED_CUSTOM_EQUIPMENT_SOURCE_KIND = "manual_edit"
NATIVE_EDIT_PARENT_FEATURE_ID_KEY = "native_edit_parent_feature_id"
NATIVE_EDIT_OPTIONALFEATURE_SECTION_KEY = "native_edit_optionalfeature_section_index"
NATIVE_EDIT_OPTIONALFEATURE_CHOICE_KEY = "native_edit_optionalfeature_choice_index"


class CharacterImportError(Exception):
    pass


@dataclass(slots=True)
class CharacterImportResult:
    definition: CharacterDefinition
    import_metadata: CharacterImportMetadata
    character_dir: Path
    state_created: bool


def iter_character_source_files(config: CampaignCharacterConfig) -> list[Path]:
    if not config.source_root.exists():
        raise CharacterImportError(f"Character source root does not exist: {config.source_root}")

    files: list[Path] = []
    for path in sorted(config.source_root.rglob("*.md")):
        relative_path = path.relative_to(config.source_root).as_posix()
        if fnmatch.fnmatch(relative_path, config.source_glob.replace("\\", "/")):
            files.append(path)
    return files


def resolve_source_path(config: CampaignCharacterConfig, source_arg: str) -> Path:
    direct_candidate = Path(source_arg)
    if direct_candidate.is_absolute() and direct_candidate.exists():
        return direct_candidate

    normalized = source_arg.replace("\\", "/").strip("/")
    candidates = [config.source_root / normalized, config.source_root / f"{normalized}.md"]
    for candidate in candidates:
        if candidate.exists():
            return candidate

    matches: list[Path] = []
    lowered = source_arg.lower()
    for source_path in iter_character_source_files(config):
        relative_path = source_path.relative_to(config.source_root).as_posix().lower()
        title = source_path.stem.lower()
        if lowered in relative_path or lowered in title:
            matches.append(source_path)

    if len(matches) == 1:
        return matches[0]
    if not matches:
        raise CharacterImportError(f"No character sheet matched '{source_arg}'.")

    options = "\n".join(
        f"  - {match.relative_to(config.source_root).as_posix()}" for match in matches[:10]
    )
    raise CharacterImportError(f"Character sheet '{source_arg}' is ambiguous. Matches:\n{options}")


def _markdown_without_fenced_literals(source: str) -> str:
    """Mask rendered code blocks without shifting original source offsets."""
    if "```" not in source and "~~~" not in source:
        return source
    normalized, boundaries = _normalize_markdown_for_block_classification(source)
    parts = []
    cursor = 0
    for start, end in _python_markdown_fenced_spans(normalized):
        original_start, original_end = boundaries[start], boundaries[end]
        parts.append(source[cursor:original_start])
        parts.append(re.sub(r"[^\r\n]", " ", source[original_start:original_end]))
        cursor = original_end
    parts.append(source[cursor:])
    return "".join(parts)


def _markdown_source_lines(markdown_text: str) -> Iterator[tuple[str, str]]:
    text = markdown_text.replace("\r\n", "\n")
    structure = _markdown_without_fenced_literals(text)
    return zip(text.split("\n"), structure.split("\n"), strict=True)


def split_sections(markdown_text: str, marker: str) -> dict[str, str]:
    sections: dict[str, list[str]] = {}
    current_key: str | None = None
    for line, structural_line in _markdown_source_lines(markdown_text):
        if structural_line.startswith(f"{marker} "):
            current_key = line[len(marker) + 1 :].strip()
            sections[current_key] = []
            continue
        if current_key is not None:
            sections[current_key].append(line)
    return {key: "\n".join(lines).strip() for key, lines in sections.items()}


def extract_first_table(section_text: str) -> list[dict[str, str]]:
    lines = _markdown_without_fenced_literals(section_text).splitlines()
    block: list[str] = []
    in_table = False
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("|"):
            block.append(stripped)
            in_table = True
            continue
        if in_table:
            break
    if len(block) < 2:
        return []
    headers = [cell.strip() for cell in block[0].strip("|").split("|")]
    rows: list[dict[str, str]] = []
    for line in block[2:]:
        values = [cell.strip() for cell in line.strip("|").split("|")]
        rows.append(
            {
                headers[index]: values[index] if index < len(values) else ""
                for index in range(len(headers))
            }
        )
    return rows


def parse_bullet_items(section_text: str) -> list[str]:
    items: list[str] = []
    current: list[str] = []
    for raw_line, structural_line in _markdown_source_lines(section_text):
        stripped = raw_line.strip()
        if not stripped:
            if current:
                current.append("")
            continue
        if structural_line.strip().startswith("- "):
            if current:
                items.append("\n".join(current).strip())
            current = [stripped[2:].strip()]
        elif current:
            current.append(stripped)
    if current:
        items.append("\n".join(current).strip())
    return items


def normalize_feature_text(value: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", str(value or "").lower()))


def activation_type_from_section_title(section_title: str) -> str:
    return ACTION_SECTION_ACTIVATION_HINTS.get(normalize_feature_text(section_title), "passive")


def normalize_feature_header_name(header: str, tracker_matches: list[dict[str, Any]]) -> str:
    if tracker_matches:
        label = str(tracker_matches[0].get("label") or "").strip()
        if label:
            return label
    named_action_match = NAMED_ACTION_COST_PATTERN.match(header.strip())
    if named_action_match:
        return named_action_match.group("label").strip()
    return header.strip()


def merge_feature_metadata(
    feature: dict[str, Any],
    *,
    activation_type: str,
    tracker_ref: str | None = None,
) -> None:
    existing_activation = str(feature.get("activation_type") or "").strip().lower()
    if activation_type and activation_type != "passive" and existing_activation in {"", "passive"}:
        feature["activation_type"] = activation_type
    if tracker_ref and not str(feature.get("tracker_ref") or "").strip():
        feature["tracker_ref"] = tracker_ref


def split_feature_source_reference(header: str) -> dict[str, str] | None:
    stripped = str(header or "").strip()
    if " - " not in stripped:
        return None
    name, suffix = (part.strip() for part in stripped.rsplit(" - ", 1))
    if not name or not suffix:
        return None
    if not SOURCE_ID_PATTERN.fullmatch(suffix):
        return None
    return {
        "name": name,
        "source": suffix,
    }


def is_generic_followup_feature(name: str, previous_name: str) -> bool:
    normalized_name = normalize_feature_text(name)
    normalized_previous = normalize_feature_text(previous_name)
    if not normalized_name or not normalized_previous or not normalized_name.startswith(normalized_previous):
        return False
    suffix = normalized_name[len(normalized_previous) :].strip()
    return suffix in GENERIC_FOLLOWUP_SUFFIXES


def feature_name_aliases(name: str) -> list[str]:
    stripped = str(name or "").strip()
    aliases: list[str] = []
    for separator in (":", " - "):
        if separator not in stripped:
            continue
        left, right = (part.strip() for part in stripped.split(separator, 1))
        for alias in (right, left):
            if alias and alias not in aliases:
                aliases.append(alias)
    return aliases


def is_standalone_metadata_feature(name: str) -> bool:
    normalized_name = normalize_feature_text(name)
    if normalized_name in STANDALONE_METADATA_TITLES:
        return True
    return bool(DETACHED_METADATA_VALUE_PATTERN.fullmatch(normalized_name))


def should_merge_tracker_only_followup_feature(
    name: str,
    previous_feature: dict[str, Any],
) -> bool:
    previous_name = str(previous_feature.get("name") or "")
    if normalize_feature_text(name) == normalize_feature_text(previous_name):
        return True
    previous_description = str(previous_feature.get("description_markdown") or "").strip()
    previous_source = str(previous_feature.get("source") or "").strip()
    previous_tracker_ref = str(previous_feature.get("tracker_ref") or "").strip()
    return (
        not previous_description
        and not previous_source
        and not previous_tracker_ref
        and ":" not in previous_name
    )


def find_feature_alias_target(
    name: str,
    features: list[dict[str, Any]],
) -> dict[str, Any] | None:
    if not features:
        return None
    if " - " not in str(name or ""):
        return None
    for alias in feature_name_aliases(name):
        normalized_alias = normalize_feature_text(alias)
        if not normalized_alias:
            continue
        for feature in reversed(features):
            if normalize_feature_text(str(feature.get("name") or "")) != normalized_alias:
                continue
            if (
                str(feature.get("description_markdown") or "").strip()
                or str(feature.get("source") or "").strip()
                or feature.get("systems_ref")
                or feature.get("page_ref")
            ):
                return feature
    return None


def is_ability_choice_followup_feature(
    name: str,
    *,
    category: str,
    previous_feature: dict[str, Any] | None,
    description: str,
    source_value: str,
) -> bool:
    if category != "feat" or previous_feature is None:
        return False
    if source_value.strip() or not description.strip():
        return False
    normalized_name = normalize_feature_text(name.replace("•", " ").replace("â€¢", " "))
    if normalized_name not in ABILITY_CHOICE_FEATURE_NAMES:
        return False
    return str(previous_feature.get("category") or "").strip() == "feat"


def merge_ability_choice_followup_feature(
    feature: dict[str, Any],
    *,
    name: str,
    description: str,
    activation_type: str,
    tracker_ref: str | None = None,
) -> None:
    label = str(name or "").replace("•", "").replace("â€¢", "").strip()
    addition = description.strip()
    if label:
        addition = f"Chosen ability: {label}.\n{addition}" if addition else f"Chosen ability: {label}."
    existing_description = str(feature.get("description_markdown") or "").strip()
    if addition:
        feature["description_markdown"] = f"{existing_description}\n\n{addition}".strip() if existing_description else addition
    merge_feature_metadata(
        feature,
        activation_type=activation_type,
        tracker_ref=tracker_ref,
    )


def find_action_feature_merge_target(
    feature: dict[str, Any],
    name_lookup: dict[str, dict[str, Any]],
) -> dict[str, Any] | None:
    feature_name = str(feature.get("name") or "").strip()
    description_key = normalize_feature_text(str(feature.get("description_markdown") or ""))
    if " - " in feature_name and description_key:
        for alias in feature_name_aliases(feature_name):
            existing = name_lookup.get(normalize_feature_text(alias))
            if existing is None:
                continue
            existing_description_key = normalize_feature_text(str(existing.get("description_markdown") or ""))
            if existing_description_key != description_key:
                continue
            if (
                str(existing.get("source") or "").strip()
                or existing.get("systems_ref")
                or existing.get("page_ref")
            ):
                return existing
    if is_detached_action_summary_feature(feature):
        summary_key = normalize_feature_text(feature_name)
        if not summary_key:
            return None
        for existing in name_lookup.values():
            existing_description_key = normalize_feature_text(str(existing.get("description_markdown") or ""))
            if existing_description_key and existing_description_key == summary_key:
                return existing
    return None


def is_detached_action_summary_feature(feature: dict[str, Any]) -> bool:
    name = str(feature.get("name") or "").strip()
    if not name:
        return False
    if str(feature.get("description_markdown") or "").strip():
        return False
    if str(feature.get("source") or "").strip():
        return False
    if feature.get("systems_ref") or feature.get("page_ref"):
        return False
    token_count = len(re.findall(r"[A-Za-z0-9]+", name))
    return token_count >= 12 or len(name) >= 80 or name[-1:] in {".", "!", "?"}


def looks_like_action_feature_header(value: str) -> bool:
    stripped = value.strip()
    if not stripped:
        return False
    if normalize_feature_text(stripped) in GENERIC_ACTION_BLOCK_TITLES:
        return True
    if REST_TRACKER_PATTERN.match(stripped):
        return True
    if NAMED_ACTION_COST_PATTERN.match(stripped):
        return True
    if ":" in stripped:
        return True
    if stripped[-1:] in {".", "!", "?"}:
        return False
    return bool(re.match(r"^[A-Z][^.!?]{0,80}$", stripped)) and len(stripped.split()) <= 8


def parse_action_feature_blocks(section_text: str) -> list[dict[str, str]]:
    blocks: list[dict[str, str]] = []
    current_header = ""
    current_lines: list[str] = []
    for raw_line, structural_line in _markdown_source_lines(section_text):
        stripped = raw_line.strip()
        if not structural_line.strip():
            if current_header:
                current_lines.append(stripped)
            continue
        if looks_like_action_feature_header(stripped):
            if current_header:
                blocks.append(
                    {
                        "header": current_header,
                        "description": "\n".join(current_lines).strip(),
                    }
                )
            current_header = stripped
            current_lines = []
            continue
        if current_header:
            current_lines.append(stripped)
            continue
        current_header = stripped
        current_lines = []
    if current_header:
        blocks.append({"header": current_header, "description": "\n".join(current_lines).strip()})
    return [block for block in blocks if str(block.get("header") or "").strip()]


def merge_feature_record(destination: dict[str, Any], source: dict[str, Any]) -> None:
    if not str(destination.get("description_markdown") or "").strip() and str(source.get("description_markdown") or "").strip():
        destination["description_markdown"] = source["description_markdown"]
    if not str(destination.get("source") or "").strip() and str(source.get("source") or "").strip():
        destination["source"] = source["source"]
    merge_feature_metadata(
        destination,
        activation_type=str(source.get("activation_type") or "passive"),
        tracker_ref=str(source.get("tracker_ref") or "").strip() or None,
    )


def merge_action_features_into_features(
    features: list[dict[str, Any]],
    action_features: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    merged_features = [dict(feature) for feature in features]
    name_lookup: dict[str, dict[str, Any]] = {}
    for feature in merged_features:
        normalized_name = normalize_feature_text(str(feature.get("name") or ""))
        if normalized_name and normalized_name not in name_lookup:
            name_lookup[normalized_name] = feature

    action_feature_names = {
        normalize_feature_text(str(feature.get("name") or ""))
        for feature in action_features
        if str(feature.get("name") or "").strip()
    }
    for feature in action_features:
        normalized_name = normalize_feature_text(str(feature.get("name") or ""))
        existing = name_lookup.get(normalized_name)
        if existing is None:
            existing = find_action_feature_merge_target(feature, name_lookup)
        if existing is not None:
            merge_feature_record(existing, feature)
            continue
        if is_detached_action_summary_feature(feature):
            continue
        cloned = dict(feature)
        merged_features.append(cloned)
        if normalized_name:
            name_lookup[normalized_name] = cloned

    compacted_features: list[dict[str, Any]] = []
    for feature in merged_features:
        name = str(feature.get("name") or "").strip()
        normalized_name = normalize_feature_text(name)
        if (
            ":" in name
            and normalized_name not in action_feature_names
            and str(feature.get("tracker_ref") or "").strip()
            and not str(feature.get("description_markdown") or "").strip()
            and not str(feature.get("source") or "").strip()
        ):
            parent_name = name.rsplit(":", 1)[0].strip()
            parent = name_lookup.get(normalize_feature_text(parent_name))
            if parent is not None and parent is not feature:
                merge_feature_metadata(parent, activation_type="passive", tracker_ref=str(feature.get("tracker_ref") or ""))
                continue
        compacted_features.append(feature)
    return compacted_features


def clean_text_value(value: str) -> str:
    return value.strip().replace("`", "")


def parse_int(value: str | None, *, strict: bool = False) -> int | None:
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned or cleaned == "--":
        return None
    if strict:
        if not re.fullmatch(r"[+-]?(?:\d+|\d{1,3}(?:,\d{3})+)", cleaned):
            return None
        return int(cleaned.replace(",", ""))
    match = re.search(r"-?\d+", cleaned.replace(",", ""))
    return int(match.group(0)) if match else None


def parse_signed_int(value: str | None, *, strict: bool = False) -> int | None:
    if strict:
        return parse_int(value, strict=True)
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned or cleaned == "--":
        return None
    match = re.search(r"[+-]?\d+", cleaned.replace(",", ""))
    return int(match.group(0)) if match else None


def parse_csv_values(value: str) -> list[str]:
    if not value.strip():
        return []
    return [item.strip() for item in value.split(",") if item.strip()]


def parse_class_level(class_level_text: str) -> list[dict[str, Any]]:
    match = re.match(r"(?P<class_name>.+?)\s+(?P<level>\d+)$", class_level_text.strip())
    if not match:
        return [{"class_name": class_level_text.strip(), "subclass_name": "", "level": 0}]
    return [
        {
            "class_name": match.group("class_name").strip(),
            "subclass_name": "",
            "level": int(match.group("level")),
        }
    ]


def build_feature_category(group_name: str) -> str:
    normalized = group_name.lower()
    tokens = set(re.findall(r"[a-z']+", normalized))
    if "species" in tokens or "traits" in tokens:
        return "species_trait"
    if "feat" in tokens or "feats" in tokens:
        return "feat"
    if "item" in tokens or "items" in tokens:
        return "item_feature"
    if "campaign" in tokens:
        return "campaign_feature"
    return "class_feature"


def build_activation_type(value: str) -> str:
    normalized = normalize_feature_text(value)
    if "bonus action" in normalized:
        return "bonus_action"
    if "reaction" in normalized:
        return "reaction"
    if re.search(r"\b\d+\s+action\b", normalized):
        return "action"
    if "special" in normalized or re.search(r"\b\d+\s+(hour|minute)s?\b", normalized):
        return "special"
    return "passive"


def build_tracker_template(
    label: str,
    *,
    current: int,
    max_value: int | None,
    reset_token: str,
    category: str,
    display_order: int,
    notes: str = "",
    source_hint: str = "",
) -> dict[str, Any]:
    reset_lookup = {
        "long rest": ("long_rest", "max", "confirm_before_reset"),
        "short rest": ("short_rest", "max", "confirm_before_reset"),
        "daily": ("daily", "max", "confirm_before_reset"),
        "manual": ("manual", "unchanged", "manual_only"),
        "never": ("never", "unchanged", "manual_only"),
        "other": ("other", "unchanged", "manual_only"),
    }
    reset_on, reset_to, rest_behavior = reset_lookup.get(
        reset_token.lower(),
        ("manual", "unchanged", "manual_only"),
    )
    return {
        "id": slugify(label),
        "label": label,
        "category": category,
        "initial_current": current,
        "max": max_value if max_value is not None else current,
        "reset_on": reset_on,
        "reset_to": reset_to,
        "rest_behavior": rest_behavior,
        "notes": notes or source_hint,
        "display_order": display_order,
    }


def merge_tracker(
    tracker_templates: dict[str, dict[str, Any]],
    tracker: dict[str, Any],
    warnings: list[str],
) -> None:
    existing = tracker_templates.get(tracker["id"])
    if existing is None:
        tracker_templates[tracker["id"]] = tracker
        return
    if existing["max"] != tracker["max"] or existing["reset_on"] != tracker["reset_on"]:
        warnings.append(
            f"Conflicting tracker definition for '{tracker['label']}'. Kept the first parsed version."
        )


def extract_trackers_from_text(
    section_text: str,
    *,
    category: str,
    display_start: int,
    warnings: list[str],
) -> list[dict[str, Any]]:
    trackers: list[dict[str, Any]] = []
    display_order = display_start
    for raw_line in _markdown_without_fenced_literals(section_text).splitlines():
        line = raw_line.strip().lstrip("-").strip()
        if not line:
            continue

        rest_match = REST_TRACKER_PATTERN.match(line)
        if rest_match:
            trackers.append(
                build_tracker_template(
                    rest_match.group("label").strip(),
                    current=int(rest_match.group("value")),
                    max_value=int(rest_match.group("value")),
                    reset_token=rest_match.group("reset"),
                    category=category,
                    display_order=display_order,
                    source_hint=line,
                )
            )
            display_order += 1
            continue

        progress_match = PROGRESS_PATTERN.match(line)
        if progress_match:
            label = progress_match.group("label").strip()
            if len(label) < 3:
                continue
            current_value = int(progress_match.group("current"))
            max_value = int(progress_match.group("max"))
            if current_value > max_value:
                warnings.append(
                    f"Skipped suspicious progress tracker line '{line}' because current exceeded max."
                )
                continue
            trackers.append(
                build_tracker_template(
                    label,
                    current=current_value,
                    max_value=max_value,
                    reset_token="manual",
                    category="custom_progress",
                    display_order=display_order,
                    source_hint=line,
                )
            )
            display_order += 1

    return trackers


def build_personality_markdown(subsections: dict[str, str]) -> str:
    ordered = [name for name in ("Personality Traits", "Ideals", "Bonds", "Flaws") if subsections.get(name)]
    blocks = [f"### {name}\n{subsections[name].strip()}" for name in ordered]
    return "\n\n".join(blocks).strip()


def parse_sheet_summary(section_text: str, warnings: list[str]) -> dict[str, Any]:
    summary_rows = extract_first_table(section_text)
    if not summary_rows:
        warnings.append("Sheet Summary table was not found.")
        return {}
    summary = {row.get("Field", "").strip(): row.get("Value", "").strip() for row in summary_rows}
    class_level_text = clean_text_value(summary.get("Class & Level", ""))
    return {
        "sheet_name": clean_text_value(summary.get("Sheet Name", "")),
        "display_name": clean_text_value(summary.get("Sheet Name", "")),
        "class_level_text": class_level_text,
        "classes": parse_class_level(class_level_text) if class_level_text else [],
        "species": clean_text_value(summary.get("Species", "")),
        "background": clean_text_value(summary.get("Background", "")),
        "alignment": clean_text_value(summary.get("Alignment", "")),
        "experience_model": clean_text_value(summary.get("Experience", "")),
        "size": clean_text_value(summary.get("Size", "")),
        "gender": clean_text_value(summary.get("Gender", "")),
        "age": clean_text_value(summary.get("Age", "")),
        "height": clean_text_value(summary.get("Height", "")),
        "weight": clean_text_value(summary.get("Weight", "")),
        "eyes": clean_text_value(summary.get("Eyes", "")),
        "hair": clean_text_value(summary.get("Hair", "")),
        "skin": clean_text_value(summary.get("Skin", "")),
        "faith": "",
        "guild": "",
        "biography_markdown": "",
        "personality_markdown": "",
    }


def parse_core_stats(section_text: str, warnings: list[str], *, sparse: bool = False) -> dict[str, Any]:
    stats_rows = extract_first_table(section_text)
    if not stats_rows:
        warnings.append("Defenses And Core Stats table was not found.")
        return {}
    stats_map = {row.get("Metric", "").strip(): row.get("Value", "").strip() for row in stats_rows}
    return {
        "armor_class": parse_int(stats_map.get("Armor Class"), strict=sparse),
        "initiative_bonus": parse_signed_int(stats_map.get("Initiative"), strict=sparse),
        "speed": clean_text_value(stats_map.get("Speed", "")),
        "max_hp": parse_int(stats_map.get("Max HP"), strict=sparse),
        "proficiency_bonus": parse_signed_int(stats_map.get("Proficiency Bonus"), strict=sparse),
        "passive_perception": parse_int(stats_map.get("Passive Perception"), strict=sparse),
        "passive_insight": parse_int(stats_map.get("Passive Insight"), strict=sparse),
        "passive_investigation": parse_int(stats_map.get("Passive Investigation"), strict=sparse),
        "ability_scores": {},
    }


def parse_ability_scores(section_text: str, *, sparse: bool = False) -> dict[str, dict[str, int | None]]:
    ability_rows = extract_first_table(section_text)
    scores: dict[str, dict[str, int | None]] = {}
    for row in ability_rows:
        ability = row.get("Ability", "").strip().lower()
        if not ability:
            continue
        scores[ability] = {
            "score": parse_int(row.get("Score"), strict=sparse),
            "modifier": parse_signed_int(row.get("Modifier"), strict=sparse),
            "save_bonus": parse_signed_int(row.get("Save"), strict=sparse),
        }
    return scores


def parse_skills(section_text: str, *, sparse: bool = False) -> list[dict[str, Any]]:
    skill_rows = extract_first_table(section_text)
    skills: list[dict[str, Any]] = []
    for row in skill_rows:
        proficiency = row.get("Proficiency", "").strip().lower()
        if sparse and proficiency in {"none", "not proficient", "untrained"}:
            proficiency_level = "none"
        elif "expert" in proficiency:
            proficiency_level = "expertise"
        elif "proficient" in proficiency:
            proficiency_level = "proficient"
        else:
            proficiency_level = None if sparse else "none"
        bonus = parse_signed_int(row.get("Bonus"), strict=sparse)
        if sparse and proficiency_level is None and bonus is None:
            continue
        skills.append(
            {
                "name": row.get("Skill", "").strip(),
                "bonus": bonus,
                "proficiency_level": proficiency_level,
            }
        )
    return skills


def parse_proficiencies(section_text: str) -> dict[str, list[str]]:
    result = {"armor": [], "weapons": [], "tools": [], "languages": []}
    for item in parse_bullet_items(_markdown_without_fenced_literals(section_text)):
        key, _, value = item.partition(":")
        normalized_key = key.strip().lower()
        parsed_values = parse_csv_values(value)
        if normalized_key == "armor":
            result["armor"] = parsed_values
        elif normalized_key == "weapons":
            result["weapons"] = parsed_values
        elif normalized_key == "tools":
            result["tools"] = parsed_values
        elif normalized_key == "languages":
            result["languages"] = parsed_values
    return result


def parse_attacks(section_text: str, *, sparse: bool = False) -> list[dict[str, Any]]:
    attack_rows = extract_first_table(section_text)
    attacks: list[dict[str, Any]] = []
    for index, row in enumerate(attack_rows, start=1):
        name = row.get("Attack", "").strip()
        if not name:
            continue
        category = "weapon"
        lowered = name.lower()
        if lowered == "unarmed strike":
            category = "unarmed"
        elif any(keyword in lowered for keyword in ("bolt", "blast", "spell")):
            category = "spell_attack"
        attacks.append(
            {
                "id": f"{slugify(name)}-{index}",
                "name": name,
                "attack_bonus": parse_signed_int(row.get("Hit"), strict=sparse),
                "damage": row.get("Damage", "").strip(),
                "damage_type": "",
                "notes": row.get("Notes", "").strip(),
                "category": category,
            }
        )
    return attacks


def parse_feature_groups(section_text: str, warnings: list[str]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    feature_groups = split_sections(section_text, "###")
    features: list[dict[str, Any]] = []
    tracker_templates: dict[str, dict[str, Any]] = {}
    display_order = 0

    for group_name, group_body in feature_groups.items():
        feature_category = build_feature_category(group_name)
        for index, item in enumerate(parse_bullet_items(group_body), start=1):
            lines = item.splitlines()
            header = lines[0].strip()
            description = "\n".join(line for line in lines[1:] if line.strip()).strip()
            source_match = split_feature_source_reference(header)
            header_name = source_match["name"].strip() if source_match else header
            source_value = source_match["source"].strip() if source_match else ""
            activation_type = build_activation_type(header)
            tracker_matches = extract_trackers_from_text(
                header,
                category=feature_category,
                display_start=display_order,
                warnings=warnings,
            )
            tracker_ref = tracker_matches[0]["id"] if tracker_matches else None
            for tracker in tracker_matches:
                merge_tracker(tracker_templates, tracker, warnings)
                display_order += 1

            anonymous_usage_match = ANONYMOUS_ACTION_COST_PATTERN.match(header_name)
            if anonymous_usage_match:
                if features:
                    tracker = build_tracker_template(
                        str(features[-1].get("name") or "Feature"),
                        current=int(anonymous_usage_match.group("value")),
                        max_value=int(anonymous_usage_match.group("value")),
                        reset_token=anonymous_usage_match.group("reset"),
                        category=feature_category,
                        display_order=display_order,
                        source_hint=header_name,
                    )
                    merge_tracker(tracker_templates, tracker, warnings)
                    display_order += 1
                    merge_feature_metadata(
                        features[-1],
                        activation_type=activation_type,
                        tracker_ref=tracker["id"],
                    )
                continue

            normalized_header_name = normalize_feature_header_name(header_name, tracker_matches)
            if (
                not description
                and not source_value
                and is_standalone_metadata_feature(normalized_header_name)
            ):
                if features:
                    merge_feature_metadata(
                        features[-1],
                        activation_type=activation_type,
                        tracker_ref=tracker_ref,
                    )
                continue
            if (
                not description
                and not source_value
                and tracker_ref
                and features
                and should_merge_tracker_only_followup_feature(normalized_header_name, features[-1])
            ):
                merge_feature_metadata(
                    features[-1],
                    activation_type=activation_type,
                    tracker_ref=tracker_ref,
                )
                continue
            if not description and not source_value:
                alias_target = find_feature_alias_target(normalized_header_name, features)
                if alias_target is not None:
                    merge_feature_metadata(
                        alias_target,
                        activation_type=activation_type,
                        tracker_ref=tracker_ref,
                    )
                    continue
            if is_ability_choice_followup_feature(
                normalized_header_name,
                category=feature_category,
                previous_feature=features[-1] if features else None,
                description=description,
                source_value=source_value,
            ):
                merge_ability_choice_followup_feature(
                    features[-1],
                    name=normalized_header_name,
                    description=description,
                    activation_type=activation_type,
                    tracker_ref=tracker_ref,
                )
                continue
            if (
                not description
                and not source_value
                and features
                and is_generic_followup_feature(normalized_header_name, str(features[-1].get("name") or ""))
            ):
                merge_feature_metadata(features[-1], activation_type=activation_type, tracker_ref=tracker_ref)
                continue

            features.append(
                {
                    "id": f"{slugify(group_name)}-{slugify(normalized_header_name)}-{index}",
                    "name": normalized_header_name,
                    "category": feature_category,
                    "source": source_value,
                    "description_markdown": description,
                    "activation_type": activation_type,
                    "tracker_ref": tracker_ref,
                }
            )
    return features, list(tracker_templates.values())


def parse_equipment(section_text: str, *, sparse: bool = False) -> list[dict[str, Any]]:
    equipment_rows = extract_first_table(section_text)
    equipment: list[dict[str, Any]] = []
    for index, row in enumerate(equipment_rows, start=1):
        item_name = row.get("Item", "").strip()
        if not item_name:
            continue
        quantity = parse_int(row.get("Qty"), strict=sparse)
        equipment.append(
            {
                "id": f"{slugify(item_name)}-{index}",
                "name": item_name,
                "default_quantity": quantity if sparse else quantity or 0,
                "weight": row.get("Weight", "").strip(),
                "notes": "",
                "tags": [],
            }
        )
    return equipment


def parse_spellcasting(section_text: str, warnings: list[str], *, sparse: bool = False) -> dict[str, Any]:
    subsections = split_sections(section_text, "###")
    structure = _markdown_without_fenced_literals(section_text)
    first_subsection = re.search(r"(?m)^### ", structure)
    preamble = section_text[:first_subsection.start()] if first_subsection is not None else section_text
    summary_rows = extract_first_table(preamble)
    summary = {row.get("Field", "").strip(): row.get("Value", "").strip() for row in summary_rows}

    slot_progression: list[dict[str, Any]] = []
    slot_level = 1
    for line in _markdown_without_fenced_literals(subsections.get("Slots", "")).splitlines():
        stripped = line.strip().removeprefix("- ").strip() if sparse else line.strip().lstrip("-").strip()
        if not stripped or stripped.lower() == "(at will)":
            continue
        if sparse and stripped == "--":
            slot_level += 1
            continue
        match = (
            re.fullmatch(r"(?P<count>\d+)\s+Slots?", stripped, re.IGNORECASE)
            if sparse else re.match(r"(?P<count>\d+)\s+Slots", stripped, re.IGNORECASE)
        )
        if not match:
            if sparse:
                raise CharacterImportError("Use a slot count or -- in each supplied Markdown spell slot position.")
            warnings.append(f"Could not parse spell slot line: {stripped}")
            continue
        slot_progression.append({"level": slot_level, "max_slots": int(match.group("count"))})
        slot_level += 1

    spell_rows = extract_first_table(subsections.get("Spells", ""))
    spells: list[dict[str, Any]] = []
    for index, row in enumerate(spell_rows, start=1):
        raw_name = row.get("Spell", "").strip()
        is_ritual = raw_name.endswith("[R]")
        spell_name = raw_name[:-3].strip() if is_ritual else raw_name
        mark = row.get("Mark", "").strip()
        spells.append(
            {
                "id": f"{slugify(spell_name)}-{index}",
                "name": spell_name,
                "mark": mark,
                "save_or_hit": row.get("Save/Hit", "").strip(),
                "casting_time": row.get("Time", "").strip(),
                "range": row.get("Range", "").strip(),
                "duration": row.get("Duration", "").strip(),
                "components": row.get("Components", "").strip(),
                "source": row.get("Source", "").strip(),
                "reference": row.get("Reference", "").strip(),
                "is_always_prepared": mark.lower() == "always",
                "is_ritual": is_ritual,
                "spell_level": None,
            }
        )

    return {
        "spellcasting_class": clean_text_value(summary.get("Spellcasting Class", "")),
        "spellcasting_ability": clean_text_value(summary.get("Spellcasting Ability", "")),
        "spell_save_dc": parse_int(summary.get("Spell Save DC"), strict=sparse),
        "spell_attack_bonus": parse_signed_int(summary.get("Spell Attack Bonus"), strict=sparse),
        "slot_progression": slot_progression,
        "spells": spells,
    }


def parse_personality_and_story(section_text: str, warnings: list[str]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    subsections = split_sections(section_text, "###")
    additional_notes = subsections.get("Additional Notes", "").strip()
    custom_sections = [
        {"title": title, "body_markdown": body.strip()}
        for title, body in subsections.items()
        if body.strip()
    ]
    return (
        {
            "additional_notes_markdown": additional_notes,
            "allies_and_organizations_markdown": "",
            "custom_sections": custom_sections,
            "personality_markdown": build_personality_markdown(subsections),
        },
        [],
    )


def parse_actions(
    section_text: str,
    warnings: list[str],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    subsections = split_sections(section_text, "###")
    custom_sections = [
        {"title": f"Actions: {title}", "body_markdown": body.strip()}
        for title, body in subsections.items()
        if body.strip()
    ]
    tracker_templates: dict[str, dict[str, Any]] = {}
    action_features: list[dict[str, Any]] = []
    display_order = 0
    action_feature_index = 0
    for title, body in subsections.items():
        for tracker in extract_trackers_from_text(
            body,
            category="class_feature",
            display_start=display_order,
            warnings=warnings,
        ):
            merge_tracker(tracker_templates, tracker, warnings)
            display_order += 1
        activation_hint = activation_type_from_section_title(title)
        for block in parse_action_feature_blocks(body):
            header = str(block.get("header") or "").strip()
            description = str(block.get("description") or "").strip()
            if normalize_feature_text(header) in GENERIC_ACTION_BLOCK_TITLES:
                continue
            tracker_matches = extract_trackers_from_text(
                header,
                category="class_feature",
                display_start=display_order,
                warnings=warnings,
            )
            tracker_ref = tracker_matches[0]["id"] if tracker_matches else None
            for tracker in tracker_matches:
                merge_tracker(tracker_templates, tracker, warnings)
                display_order += 1
            normalized_header = normalize_feature_header_name(header, tracker_matches)
            if (
                not description
                and normalize_feature_text(normalized_header) in STANDALONE_METADATA_TITLES
            ):
                continue
            activation_type = build_activation_type(header)
            if activation_type == "passive":
                activation_type = activation_hint
            action_feature_index += 1
            action_features.append(
                {
                    "id": f"actions-{slugify(normalized_header)}-{action_feature_index}",
                    "name": normalized_header,
                    "category": "class_feature",
                    "source": "",
                    "description_markdown": description,
                    "activation_type": activation_type,
                    "tracker_ref": tracker_ref,
                }
            )
    return custom_sections, list(tracker_templates.values()), action_features


def _require_character_source_markdown(raw_text: str) -> None:
    if is_presentation_markdown(raw_text):
        raise CharacterImportError(
            "CPW presentation Markdown cannot be imported. Use the original Character source sheet."
        )


def _supplied_markdown_fields(fields: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in fields.items() if value not in (None, "", "--", [], {})}


def _supplied_markdown_rows(rows: list[dict[str, Any]], label: str = "name") -> list[dict[str, Any]]:
    return [supplied for row in rows if (supplied := _supplied_markdown_fields(row)).get(label)]


def parse_character_sheet_text(
    campaign_slug: str,
    raw_text: str,
    *,
    source_path: Path | str,
    source_type: str,
    imported_from: str,
    parser_version: str = PARSER_VERSION,
    character_slug: str | None = None,
    normalize: bool = True,
) -> tuple[CharacterDefinition, CharacterImportMetadata]:
    _require_character_source_markdown(raw_text)
    sections = split_sections(raw_text, "##")
    warnings: list[str] = []
    markdown_source = source_type == "markdown_character_sheet"

    profile = parse_sheet_summary(sections.get("Sheet Summary", ""), warnings)
    if markdown_source:
        profile = _supplied_markdown_fields(profile)
        if "class_level_text" not in profile:
            profile.pop("classes", None)
        for row in profile.get("classes", []):
            if row["level"] <= 0:
                row.pop("level")
            row.pop("subclass_name")
    source_name = imported_from.strip() or Path(str(source_path)).name
    fallback_name = source_name.replace(" - Character Sheet", "").replace(".pdf", "").strip()
    name = profile.get("display_name") or fallback_name
    resolved_character_slug = character_slug or slugify(name)
    try:
        validate_character_slug(resolved_character_slug)
    except CharacterPathSafetyError as exc:
        raise CharacterImportError(str(exc)) from exc

    stats = parse_core_stats(sections.get("Defenses And Core Stats", ""), warnings, sparse=markdown_source)
    stats["ability_scores"] = parse_ability_scores(sections.get("Ability Scores", ""), sparse=markdown_source)
    # A fresh source score is an explicit input before app-managed overlays.
    # Reimport's existing progression precedence may later retain older inputs.
    from .character_ability_inputs import LABELS, effective_scores, seed_base_inputs
    if markdown_source:
        ability_scores = stats["ability_scores"]
        stats["ability_scores"] = {
            label.lower(): supplied
            for key, label in LABELS.items()
            if (supplied := _supplied_markdown_fields(ability_scores.get(key, ability_scores.get(label.lower(), {}))))
        }
        stats = _supplied_markdown_fields(stats)
    seed_base_inputs(stats, effective_scores(stats), provenance="fresh_imported_source")
    ability_scores = stats.get("ability_scores", {})
    stats["ability_inputs"]["scores"] = {
        key: row for key, row in stats["ability_inputs"]["scores"].items()
        if type(ability_scores.get(key, ability_scores.get(LABELS[key].lower(), {})).get("score")) is int
    }
    skills = parse_skills(sections.get("Skills", ""), sparse=markdown_source)
    proficiencies = parse_proficiencies(sections.get("Proficiencies And Languages", ""))
    attacks = parse_attacks(sections.get("Attacks And Cantrips", ""), sparse=markdown_source)
    features, feature_trackers = parse_feature_groups(sections.get("Features And Traits", ""), warnings)
    _, action_trackers, action_features = parse_actions(sections.get("Actions", ""), warnings)
    features = merge_action_features_into_features(features, action_features)
    reference_notes, note_trackers = parse_personality_and_story(
        sections.get("Personality And Story", ""),
        warnings,
    )
    spellcasting = parse_spellcasting(sections.get("Spellcasting", ""), warnings, sparse=markdown_source)
    equipment_catalog = parse_equipment(sections.get("Equipment", ""), sparse=markdown_source)

    tracker_templates: dict[str, dict[str, Any]] = {}
    for tracker in feature_trackers + action_trackers + note_trackers:
        merge_tracker(tracker_templates, tracker, warnings)

    custom_sections = list(reference_notes.get("custom_sections") or [])
    if reference_notes.get("personality_markdown"):
        profile["personality_markdown"] = reference_notes["personality_markdown"]
    reference_notes = {
        "additional_notes_markdown": reference_notes.get("additional_notes_markdown", ""),
        "allies_and_organizations_markdown": reference_notes.get("allies_and_organizations_markdown", ""),
        "custom_sections": custom_sections,
    }
    if markdown_source:
        skills = _supplied_markdown_rows(skills)
        proficiencies = _supplied_markdown_fields({
            key: [value for value in values if value != "--"] for key, values in proficiencies.items()
        })
        attacks = _supplied_markdown_rows(attacks)
        features = _supplied_markdown_rows(features)
        for feature in features:
            if feature.get("activation_type") == "passive":
                feature.pop("activation_type")
        equipment_catalog = _supplied_markdown_rows(equipment_catalog)
        spellcasting["spells"] = _supplied_markdown_rows(spellcasting["spells"])
        for spell in spellcasting["spells"]:
            if "mark" not in spell:
                spell.pop("is_always_prepared")
            if not spell["is_ritual"]:
                spell.pop("is_ritual")
        spellcasting = _supplied_markdown_fields(spellcasting)
        reference_notes["custom_sections"] = [
            row for row in custom_sections if row["body_markdown"] != "--"
        ]
        personality = {
            title: body for title, body in split_sections(profile.pop("personality_markdown", ""), "###").items()
            if body != "--"
        }
        if personality:
            profile["personality_markdown"] = build_personality_markdown(personality)
        reference_notes = _supplied_markdown_fields(reference_notes)
        if not stats["ability_inputs"]["scores"]:
            stats.pop("ability_inputs")
        if not any((profile, stats, skills, proficiencies, attacks, features,
                    spellcasting, equipment_catalog, reference_notes, tracker_templates)):
            raise CharacterImportError("Markdown must contain a usable value in a supported Character sheet section.")

    definition = CharacterDefinition(
        campaign_slug=campaign_slug,
        character_slug=resolved_character_slug,
        name=name,
        status="active",
        profile=profile,
        stats=stats,
        skills=skills,
        proficiencies=proficiencies,
        attacks=attacks,
        features=features,
        spellcasting=spellcasting,
        equipment_catalog=equipment_catalog,
        reference_notes=reference_notes,
        resource_templates=list(tracker_templates.values()),
        source={
            "source_path": str(source_path),
            "source_type": source_type,
            "imported_from": imported_from,
            "imported_at": isoformat(utcnow()),
            "parse_warnings": warnings,
        },
    )
    if normalize:
        definition = normalize_definition_to_native_model(definition)
    import_metadata = CharacterImportMetadata(
        campaign_slug=campaign_slug,
        character_slug=resolved_character_slug,
        source_path=str(source_path),
        imported_at_utc=isoformat(utcnow()),
        parser_version=parser_version,
        import_status="warning" if warnings else "clean",
        warnings=warnings,
    )
    return definition, import_metadata


def parse_character_sheet(
    campaign_slug: str,
    source_path: Path,
    *,
    character_slug: str | None = None,
) -> tuple[CharacterDefinition, CharacterImportMetadata]:
    definition, metadata = _parse_markdown_character_sheet(
        campaign_slug, source_path, source_path.read_text(encoding="utf-8"), character_slug=character_slug,
    )
    return normalize_definition_to_native_model(definition), metadata


def _parse_markdown_character_sheet(
    campaign_slug: str,
    source_path: Path,
    raw_text: str,
    *,
    character_slug: str | None,
) -> tuple[CharacterDefinition, CharacterImportMetadata]:
    return parse_character_sheet_text(
        campaign_slug,
        raw_text,
        source_path=source_path,
        source_type="markdown_character_sheet",
        imported_from=source_path.name,
        parser_version=PARSER_VERSION,
        character_slug=character_slug,
        normalize=False,
    )


def _match_markdown_rows(
    supplied: list[dict[str, Any]],
    retained: list[dict[str, Any]],
    *,
    label: str | None,
    key_builder=None,
) -> list[dict[str, Any] | None]:
    def match_keys(row):
        keys = [key for key in key_builder(row) if key[0] != "id"] if key_builder else []
        value = _normalize_import_match_text(row.get(label)) if label else ""
        if value:
            keys.append(("markdown-label", value))
        return keys

    return _match_import_overrides(supplied, retained, match_keys, reimport=True)


def _merge_markdown_rows(
    supplied: list[dict[str, Any]],
    retained: list[dict[str, Any]],
    *,
    label: str | None = None,
    key_builder=None,
    retained_ids: dict[str, str] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, str]]:
    if not supplied:
        return retained, {}
    retained_ids = retained_ids or {}
    unbound = [row for row in supplied if row.get("id") not in retained_ids]
    unbound_matches = iter(_match_markdown_rows(unbound, retained, label=label, key_builder=key_builder))
    updates = {}
    additions = []
    remapped_ids = {}
    existing_ids = {row.get("id") for row in retained}
    for row in supplied:
        source_id = row.get("id")
        if source_id in retained_ids:
            bound = [entry for entry in retained if entry.get("id") == retained_ids[source_id]]
            if len(bound) != 1:
                raise CharacterImportError("Markdown reimport needs an exact saved feature tracker.")
            previous = bound[0]
        else:
            previous = next(unbound_matches)
        if previous is None:
            if source_id:
                if source_id in existing_ids:
                    raise CharacterImportError("Markdown reimport could not disambiguate a saved Character row.")
                existing_ids.add(source_id)
            additions.append(row)
            continue
        if id(previous) in updates:
            raise CharacterImportError("Markdown reimport would update one saved Character row more than once.")
        merged = {**previous, **row}
        if previous.get("page_ref") and previous.get("name"):
            merged["name"] = previous["name"]
        previous_id = previous.get("id")
        if source_id and previous_id:
            merged["id"] = previous_id
            remapped_ids[source_id] = previous_id
        updates[id(previous)] = merged
    return [updates.get(id(row), row) for row in retained] + additions, remapped_ids


def _merge_markdown_personality(retained: str, supplied: str) -> str:
    sections = split_sections(supplied, "###")
    structure = _markdown_without_fenced_literals(retained)
    parts = []
    cursor = 0
    for heading in re.finditer(r"(?m)^#{1,6} [^\r\n]+(?:\r?\n|$)", structure):
        parts.append(retained[cursor:heading.start()])
        parts.append(retained[heading.start():heading.end()])
        cursor = heading.end()
    parts.append(retained[cursor:])
    amended: set[str] = set()
    for index in range(1, len(parts), 2):
        heading = parts[index]
        title = heading[4:].strip() if heading.startswith("### ") else ""
        if title not in sections:
            continue
        if title in amended:
            raise CharacterImportError("Markdown reimport cannot match a repeated saved personality heading.")
        amended.add(title)
        separator = "\n" if heading.endswith("\n") else "\n\n"
        parts[index + 1] = separator + sections[title] + ("\n\n" if index + 2 < len(parts) else "")
    pending = build_personality_markdown({title: body for title, body in sections.items() if title not in amended})
    merged = "".join(parts)
    if pending:
        merged += ("\n\n" if merged and not merged.endswith("\n\n") else "") + pending
    return merged


def _merge_markdown_reimport(
    imported: CharacterDefinition, existing: CharacterDefinition,
) -> CharacterDefinition:
    """Overlay source observations on the exact retained Character."""
    from .character_ability_inputs import LABELS, VERSION

    payload = deepcopy(existing.to_dict())
    payload["source"] = imported.source
    if "sheet_name" in imported.profile:
        payload["name"] = imported.name
    profile = dict(imported.profile)
    classes = profile.pop("classes", [])
    if classes:
        payload["profile"]["classes"], _ = _merge_markdown_rows(
            classes, ensure_profile_class_rows(existing.profile), label="class_name",
        )
    if personality := profile.pop("personality_markdown", ""):
        profile["personality_markdown"] = _merge_markdown_personality(
            str(existing.profile.get("personality_markdown") or ""), personality,
        )
    payload["profile"].update(profile)

    for key, observations in imported.proficiencies.items():
        payload["proficiencies"][key] = [*existing.proficiencies.get(key, []), *observations]
    notes = dict(imported.reference_notes)
    custom_sections = notes.pop("custom_sections", [])
    if custom_sections:
        payload["reference_notes"]["custom_sections"], _ = _merge_markdown_rows(
            custom_sections, list(existing.reference_notes.get("custom_sections") or []), label="title",
        )
    payload["reference_notes"].update(notes)

    spellcasting = dict(imported.spellcasting)
    for field, key_builder in (
        ("spells", _spell_match_keys),
        ("slot_progression", lambda row: [("slot-level", row.get("level"))]),
    ):
        observations = spellcasting.pop(field, [])
        if observations:
            payload["spellcasting"][field], _ = _merge_markdown_rows(
                observations, list(existing.spellcasting.get(field) or []), key_builder=key_builder,
            )
    payload["spellcasting"].update(spellcasting)
    # Convergence verifies and carries native grant ownership separately.
    payload["spellcasting"].pop("native_spell_grants", None)

    stats = dict(imported.stats)
    scores = stats.pop("ability_scores", {})
    inputs = stats.pop("ability_inputs", {}).get("scores", {})
    payload["stats"].update(stats)
    if scores:
        retained_scores = dict(payload["stats"].get("ability_scores") or {})
        for key, label in LABELS.items():
            label = label.lower()
            if label not in scores:
                continue
            stored_key = key if key in retained_scores else label
            retained = retained_scores.get(stored_key, {})
            retained = retained if isinstance(retained, dict) else {"score": retained}
            retained_scores[stored_key] = {**retained, **scores[label]}
        payload["stats"]["ability_scores"] = retained_scores
    if inputs:
        retained_inputs = payload["stats"].get("ability_inputs") or {}
        retained_scores = retained_inputs.get("scores", {}) if retained_inputs.get("version") == VERSION else {}
        payload["stats"]["ability_inputs"] = {"version": VERSION, "scores": {**retained_scores, **inputs}}

    feature_matches = _match_markdown_rows(
        imported.features, payload["features"], label="name", key_builder=_feature_match_keys,
    )
    tracker_bindings: dict[str, str] = {}
    for observation, previous in zip(imported.features, feature_matches, strict=True):
        parsed_tracker = observation.get("tracker_ref")
        saved_tracker = previous.get("tracker_ref") if previous is not None else None
        if parsed_tracker and saved_tracker:
            if tracker_bindings.setdefault(parsed_tracker, saved_tracker) != saved_tracker:
                raise CharacterImportError("Markdown reimport would assign one tracker to different saved trackers.")
    payload["resource_templates"], tracker_ids = _merge_markdown_rows(
        imported.resource_templates, payload["resource_templates"], label="label",
        key_builder=_resource_template_match_keys, retained_ids=tracker_bindings,
    )
    features = [
        {**row, "tracker_ref": tracker_ids[row["tracker_ref"]]} if row.get("tracker_ref") in tracker_ids else row
        for row in imported.features
    ]
    for field, observations, key_builder in (
        ("skills", imported.skills, None),
        ("attacks", imported.attacks, _attack_match_keys),
        ("features", features, _feature_match_keys),
        ("equipment_catalog", imported.equipment_catalog, _equipment_match_keys),
    ):
        payload[field], _ = _merge_markdown_rows(
            observations, payload[field], label="name", key_builder=key_builder,
        )
    return CharacterDefinition.from_dict(payload)


def render_character_yaml(path_name: str, payload: dict[str, Any]) -> str:
    normalized_payload = (
        sanitize_selected_markdown_fields(
            payload,
            CHARACTER_DEFINITION_RICH_MARKDOWN_FIELDS,
        )
        if path_name == "definition.yaml"
        else payload
    )
    return yaml.safe_dump(
        normalized_payload,
        sort_keys=False,
        allow_unicode=True,
        default_flow_style=False,
    )


def write_yaml(path: Path, payload: dict[str, Any]) -> None:
    if path.name in {"definition.yaml", "import.yaml"}:
        from .committed_publication import active
        if active():
            raise CharacterImportError("Activated Character sources require the publication coordinator.")
    atomic_write_text(
        path,
        render_character_yaml(path.name, payload),
        encoding="utf-8",
    )


def _normalize_import_match_text(value: Any) -> str:
    return str(value or "").strip().lower()


def _hash_import_identity(prefix: str, identity: str) -> str:
    return f"{prefix}:{sha1(identity.encode('utf-8')).hexdigest()[:16]}"


def _load_existing_character_definition(
    character_dir: Path, *, campaign_slug: str | None = None,
    character_slug: str | None = None,
) -> CharacterDefinition | None:
    from .committed_publication import active
    if active():
        from .committed_character_publication import exact_character
        if not campaign_slug or not character_slug:
            raise CharacterImportError("Activated Character lookup requires exact campaign and Character identity.")
        source = exact_character(campaign_slug, character_slug)
        if source is None:
            return None
        payload = yaml.safe_load(source["primary_bytes"].decode("utf-8"))
        return CharacterDefinition.from_dict(payload)
    definition_path = character_dir / "definition.yaml"
    if not definition_path.exists():
        return None

    existing_payload = yaml.safe_load(definition_path.read_text(encoding="utf-8")) or {}
    if not isinstance(existing_payload, dict) or not existing_payload.get("character_slug"):
        return None

    try:
        return CharacterDefinition.from_dict(existing_payload)
    except ValueError:
        return None


def load_existing_character_definition(character_dir: Path) -> CharacterDefinition | None:
    return _load_existing_character_definition(character_dir)


def _attack_match_keys(payload: dict[str, Any]) -> list[tuple[Any, ...]]:
    attack_id = str(payload.get("id") or "").strip()
    systems_ref = dict(payload.get("systems_ref") or {})
    page_ref = _normalize_page_ref_payload(payload.get("page_ref"))
    explicit_identity = _normalize_explicit_link_identity(
        systems_ref=systems_ref,
        page_ref=page_ref,
    )
    tail = (
        payload.get("attack_bonus"),
        _normalize_import_match_text(payload.get("damage")),
        _normalize_import_match_text(payload.get("damage_type")),
        _normalize_import_match_text(payload.get("notes")),
        _normalize_import_match_text(payload.get("category")),
    )
    keys: list[tuple[Any, ...]] = []
    if attack_id:
        keys.append(("id", attack_id))
    if explicit_identity:
        keys.append(("explicit", explicit_identity, *tail))
    keys.extend(("name", candidate, *tail) for candidate in _merge_name_candidates(payload.get("name")))
    return keys


def _equipment_match_keys(payload: dict[str, Any]) -> list[tuple[Any, ...]]:
    equipment_id = str(payload.get("id") or "").strip()
    systems_ref = dict(payload.get("systems_ref") or {})
    page_ref = _normalize_page_ref_payload(payload.get("page_ref"))
    explicit_identity = _normalize_explicit_link_identity(
        systems_ref=systems_ref,
        page_ref=page_ref,
    )
    tail = (
        _normalize_import_match_text(payload.get("weight")),
        _normalize_import_match_text(payload.get("notes")),
        bool(payload.get("is_currency_only")),
        _normalize_import_match_text(payload.get("source_kind")),
    )
    keys: list[tuple[Any, ...]] = []
    if equipment_id:
        keys.append(("id", equipment_id))
    if explicit_identity:
        keys.append(("explicit", explicit_identity, *tail))
    keys.extend(("name", candidate, *tail) for candidate in _merge_name_candidates(payload.get("name")))
    return keys


def _spell_match_keys(payload: dict[str, Any]) -> list[tuple[Any, ...]]:
    spell_id = str(payload.get("id") or "").strip()
    class_row_id = str(payload.get("class_row_id") or "").strip()
    source_row_id = str(payload.get("spell_source_row_id") or "").strip()
    source_row_kind = str(payload.get("spell_source_row_kind") or "source").strip() or "source"
    if class_row_id:
        tail = ("class", class_row_id)
    elif source_row_id:
        tail = (source_row_kind, source_row_id)
    else:
        tail = ()
    systems_ref = dict(payload.get("systems_ref") or {})
    page_ref = _normalize_page_ref_payload(payload.get("page_ref"))
    explicit_identity = _normalize_explicit_link_identity(
        systems_ref=systems_ref,
        page_ref=page_ref,
    )
    keys: list[tuple[Any, ...]] = []
    if spell_id:
        keys.append(("id", spell_id, *tail))
    if explicit_identity:
        keys.append(("explicit", explicit_identity, *tail))
    spell_key = _spell_payload_key(payload)
    if spell_key:
        keys.append(("spell-key", spell_key.strip().lower(), *tail))
    keys.extend(("name", candidate, *tail) for candidate in _merge_name_candidates(payload.get("name")))
    return keys


def _feature_match_keys(payload: dict[str, Any]) -> list[tuple[Any, ...]]:
    feature_id = str(payload.get("id") or "").strip()
    systems_ref = dict(payload.get("systems_ref") or {})
    page_ref = _normalize_page_ref_payload(payload.get("page_ref"))
    parent_feature_id = str(payload.get(NATIVE_EDIT_PARENT_FEATURE_ID_KEY) or "").strip()
    optionalfeature_section = str(payload.get(NATIVE_EDIT_OPTIONALFEATURE_SECTION_KEY) or "").strip()
    optionalfeature_choice = str(payload.get(NATIVE_EDIT_OPTIONALFEATURE_CHOICE_KEY) or "").strip()
    explicit_identity = _normalize_explicit_link_identity(
        systems_ref=systems_ref,
        page_ref=page_ref,
    )
    keys: list[tuple[Any, ...]] = []
    if feature_id:
        keys.append(("id", feature_id))
    if explicit_identity:
        keys.append(("explicit", explicit_identity))
    if parent_feature_id:
        keys.append(
            (
                "native-edit-parent",
                parent_feature_id,
                optionalfeature_section,
                optionalfeature_choice,
            )
        )
    keys.append(
        (
            "feature",
            _normalize_import_match_text(payload.get("category")),
            _normalize_import_match_text(payload.get("name")),
            _normalize_import_match_text(payload.get("source")),
            _normalize_import_match_text(payload.get("description_markdown")),
            _normalize_import_match_text(payload.get("activation_type")),
        )
    )
    keys.append(
        (
            "feature-core",
            _normalize_import_match_text(payload.get("category")),
            _normalize_import_match_text(payload.get("name")),
            _normalize_import_match_text(payload.get("source")),
            _normalize_import_match_text(payload.get("description_markdown")),
        )
    )
    return keys


def _resource_template_match_keys(payload: dict[str, Any]) -> list[tuple[Any, ...]]:
    template_id = str(payload.get("id") or "").strip()
    keys: list[tuple[Any, ...]] = []
    if template_id:
        keys.append(("id", template_id))
    keys.append(
        (
            "resource",
            _normalize_import_match_text(payload.get("label")),
            _normalize_import_match_text(payload.get("category")),
            payload.get("max"),
            _normalize_import_match_text(payload.get("reset_on")),
            _normalize_import_match_text(payload.get("notes")),
        )
    )
    return keys


def _build_existing_match_lookup(
    entries: list[dict[str, Any]],
    key_builder,
) -> dict[tuple[Any, ...], dict[str, Any]]:
    lookup: dict[tuple[Any, ...], dict[str, Any]] = {}
    for entry in entries:
        payload = dict(entry or {})
        for key in key_builder(payload):
            lookup.setdefault(key, payload)
    return lookup


def _matched_existing_entry(
    payload: dict[str, Any],
    existing_lookup: dict[tuple[Any, ...], dict[str, Any]],
    key_builder,
) -> dict[str, Any] | None:
    for key in key_builder(payload):
        existing = existing_lookup.get(key)
        if existing is not None:
            return existing
    return None


def _match_import_overrides(
    incoming: list[dict[str, Any]], retained: list[dict[str, Any]], key_builder, *, reimport: bool,
) -> list[dict[str, Any] | None]:
    if not reimport:
        lookup = _build_existing_match_lookup(retained, key_builder)
        return [_matched_existing_entry(dict(row or {}), lookup, key_builder) for row in incoming]

    by_key: dict[tuple[Any, ...], set[int]] = {}
    for index, record in enumerate(retained):
        for key in key_builder(dict(record or {})):
            by_key.setdefault(key, set()).add(index)

    observed = set()
    matches = []
    for record in incoming:
        payload = dict(record or {})
        keys = key_builder(payload)
        row_id = str(payload.get("id") or "").strip()
        # Item, attack, spell and feature parsers generate name/index IDs.
        # A source row's position cannot resolve indistinguishable observations.
        name = slugify(str(payload.get("name") or ""))
        if name and re.fullmatch(r"(?:.+-)?" + re.escape(name) + r"-[1-9][0-9]*", row_id):
            keys = [key for key in keys if key[0] != "id"] + [key for key in keys if key[0] == "id"]
        by_strength: dict[str, set[int]] = {}
        for key in keys:
            by_strength.setdefault(key[0], set()).update(by_key.get(key, ()))
        candidates = next((indices for indices in by_strength.values() if indices), set())
        if not candidates:
            matches.append(None)
            continue
        if len(candidates) != 1 or not observed.isdisjoint(candidates):
            raise CharacterImportError(
                "Reimport could not match Character rows one-to-one. Review retained overrides and the source sheet before retrying."
            )
        index = next(iter(candidates))
        observed.add(index)
        matches.append(retained[index])
    return matches


def _clone_link_payload(value: Any) -> Any:
    if isinstance(value, dict):
        return dict(value)
    return value


def _preserve_retained_links(payload, existing):
    if not (existing.get("systems_ref") or existing.get("page_ref")):
        return
    for field in ("systems_ref", "page_ref"):
        if existing.get(field):
            payload[field] = _clone_link_payload(existing[field])
        else:
            payload.pop(field, None)


def _merge_existing_native_managed_entries(
    imported_entries: list[dict[str, Any]],
    existing_entries: list[dict[str, Any]],
    *,
    key_builder,
    include_entry,
) -> list[dict[str, Any]]:
    merged = [dict(entry or {}) for entry in imported_entries]
    lookup = _build_existing_match_lookup(merged, key_builder)
    for existing in existing_entries:
        payload = dict(existing or {})
        if not include_entry(payload):
            continue
        if _matched_existing_entry(payload, lookup, key_builder) is not None:
            continue
        merged.append(payload)
        for key in key_builder(payload):
            lookup.setdefault(key, payload)
    return merged


def _is_native_managed_feature_overlay(payload: dict[str, Any]) -> bool:
    return (
        str(payload.get("category") or "").strip()
        == NATIVE_MANAGED_CUSTOM_FEATURE_CATEGORY
    )


def _is_native_edit_generated_feature_overlay(payload: dict[str, Any]) -> bool:
    return bool(str(payload.get(NATIVE_EDIT_PARENT_FEATURE_ID_KEY) or "").strip())


def _is_native_managed_equipment_overlay(payload: dict[str, Any]) -> bool:
    return (
        str(payload.get("source_kind") or "").strip()
        == NATIVE_MANAGED_CUSTOM_EQUIPMENT_SOURCE_KIND
    )


def _is_native_managed_spell_overlay(payload: dict[str, Any]) -> bool:
    return bool(
        str(payload.get("spell_source_row_id") or "").strip()
        or str(payload.get("grant_source_label") or "").strip()
        or str(payload.get("spell_access_type") or "").strip()
        or list(payload.get("campaign_option_sources") or [])
        or list(payload.get("campaign_option_replaced_by") or [])
    )


def _is_native_progression_managed_feature_overlay(
    payload: dict[str, Any],
    *,
    preserve_legacy_unmarked: bool,
) -> bool:
    feature_payload = dict(payload or {})
    systems_ref = dict(feature_payload.get("systems_ref") or {})
    entry_type = str(systems_ref.get("entry_type") or "").strip().lower()
    category = str(feature_payload.get("category") or "").strip().lower()
    if entry_type not in {"feat", "optionalfeature"} and category != "feat":
        return False
    if str(feature_payload.get("source_kind") or "").strip() == NATIVE_PROGRESSION_FEATURE_SOURCE_KIND:
        return True
    return preserve_legacy_unmarked


def _should_preserve_feature_overlay(
    payload: dict[str, Any],
    *,
    preserve_legacy_native_progression_features: bool,
) -> bool:
    return (
        _is_native_managed_feature_overlay(payload)
        or _is_native_edit_generated_feature_overlay(payload)
        or (
            _is_native_progression_managed_feature_overlay(
                payload,
                preserve_legacy_unmarked=preserve_legacy_native_progression_features,
            )
        )
    )


def _has_native_level_up_history(source_payload: dict[str, Any]) -> bool:
    native_progression = dict(source_payload.get("native_progression") or {})
    return any(
        str(entry.get("kind") or "").strip() == "level_up"
        for entry in list(native_progression.get("history") or [])
        if isinstance(entry, dict)
    )


def _merge_existing_native_managed_overlays(
    definition: CharacterDefinition,
    existing_definition: CharacterDefinition,
) -> CharacterDefinition:
    payload = deepcopy(definition.to_dict())
    existing_payload = deepcopy(existing_definition.to_dict())
    preserve_legacy_native_progression_features = _has_native_level_up_history(
        dict(existing_payload.get("source") or {})
    )
    include_feature_entry = lambda entry: _should_preserve_feature_overlay(
        entry,
        preserve_legacy_native_progression_features=preserve_legacy_native_progression_features,
    )

    merged_features = _merge_existing_native_managed_entries(
        list(payload.get("features") or []),
        list(existing_payload.get("features") or []),
        key_builder=_feature_match_keys,
        include_entry=include_feature_entry,
    )
    payload["features"] = merged_features

    payload["equipment_catalog"] = _merge_existing_native_managed_entries(
        list(payload.get("equipment_catalog") or []),
        list(existing_payload.get("equipment_catalog") or []),
        key_builder=_equipment_match_keys,
        include_entry=_is_native_managed_equipment_overlay,
    )

    native_feature_tracker_refs = {
        str(feature.get("tracker_ref") or "").strip()
        for feature in merged_features
        if include_feature_entry(feature)
        and str(feature.get("tracker_ref") or "").strip()
    }
    if native_feature_tracker_refs:
        resource_templates = [dict(template or {}) for template in list(payload.get("resource_templates") or [])]
        existing_templates = [dict(template or {}) for template in list(existing_payload.get("resource_templates") or [])]
        existing_lookup = _build_existing_match_lookup(resource_templates, _resource_template_match_keys)
        for template in existing_templates:
            template_payload = dict(template or {})
            template_id = str(template_payload.get("id") or "").strip()
            if template_id not in native_feature_tracker_refs:
                continue
            if _matched_existing_entry(template_payload, existing_lookup, _resource_template_match_keys) is not None:
                continue
            resource_templates.append(template_payload)
            for key in _resource_template_match_keys(template_payload):
                existing_lookup.setdefault(key, template_payload)
        payload["resource_templates"] = resource_templates

    spellcasting = dict(payload.get("spellcasting") or {})
    existing_spellcasting = dict(existing_payload.get("spellcasting") or {})
    spellcasting["spells"] = _merge_existing_native_managed_entries(
        list(spellcasting.get("spells") or []),
        list(existing_spellcasting.get("spells") or []),
        key_builder=_spell_match_keys,
        include_entry=_is_native_managed_spell_overlay,
    )
    replacement_bases = _merge_existing_native_managed_entries(
        list(spellcasting.get("campaign_option_replacement_bases") or []),
        list(existing_spellcasting.get("campaign_option_replacement_bases") or []),
        key_builder=_spell_match_keys,
        include_entry=_is_native_managed_spell_overlay,
    )
    if replacement_bases:
        spellcasting["campaign_option_replacement_bases"] = replacement_bases
    else:
        spellcasting.pop("campaign_option_replacement_bases", None)
    payload["spellcasting"] = spellcasting
    return CharacterDefinition.from_dict(payload)


def _preserve_existing_profile_refs(
    imported_profile: dict[str, Any],
    existing_profile: dict[str, Any],
    *,
    reimport: bool,
) -> dict[str, Any]:
    def _class_row_identity(row: dict[str, Any]) -> tuple[str, str, str, str]:
        payload = dict(row or {})
        systems_ref = dict(payload.get("systems_ref") or {})
        subclass_ref = dict(payload.get("subclass_ref") or {})
        return (
            str(systems_ref.get("source_id") or "").strip().upper(),
            str(systems_ref.get("slug") or payload.get("class_name") or "").strip().lower(),
            str(subclass_ref.get("source_id") or "").strip().upper(),
            str(subclass_ref.get("slug") or payload.get("subclass_name") or "").strip().lower(),
        )

    profile = dict(imported_profile or {})
    previous_profile = dict(existing_profile or {})
    for field, label_field in (
        ("class_ref", None), ("subclass_ref", None), ("species_ref", "species"), ("background_ref", "background"),
    ):
        label = _normalize_import_match_text(profile.get(label_field)) if label_field else ""
        if previous_profile.get(field) and (
            not profile.get(field)
            or reimport and label and label == _normalize_import_match_text(previous_profile.get(label_field))
        ):
            profile[field] = dict(previous_profile[field])
    imported_classes = ensure_profile_class_rows(profile)
    existing_classes = ensure_profile_class_rows(previous_profile)
    if imported_classes and existing_classes:
        existing_by_row_id = {
            str(row.get("row_id") or "").strip(): dict(row)
            for row in existing_classes
            if str(row.get("row_id") or "").strip()
        }
        existing_by_identity = {
            _class_row_identity(row): dict(row)
            for row in existing_classes
            if any(_class_row_identity(row))
        }
        preserved_classes: list[dict[str, Any]] = []
        for index, imported_row in enumerate(imported_classes):
            payload = dict(imported_row or {})
            row_id = str(payload.get("row_id") or "").strip()
            existing_row = existing_by_row_id.get(row_id)
            if existing_row is None:
                existing_row = existing_by_identity.get(_class_row_identity(payload))
            if existing_row is None and index < len(existing_classes):
                existing_row = dict(existing_classes[index] or {})
            if existing_row is not None:
                payload["row_id"] = str(existing_row.get("row_id") or row_id).strip() or row_id
                for field, label_field in (("systems_ref", "class_name"), ("subclass_ref", "subclass_name")):
                    label = _normalize_import_match_text(payload.get(label_field))
                    previous_label = _normalize_import_match_text(existing_row.get(label_field))
                    preserve = not payload.get(field) or reimport and label and label == previous_label
                    if existing_row.get(field) and preserve:
                        payload[field] = dict(existing_row[field])
            preserved_classes.append(payload)
        profile["classes"] = preserved_classes
        if reimport:
            profile = sync_profile_class_summary(profile)
    return profile


def _preserve_existing_source_metadata(
    imported_source: dict[str, Any],
    existing_source: dict[str, Any],
) -> dict[str, Any]:
    source = dict(imported_source or {})
    previous_source = dict(existing_source or {})
    existing_native_progression = dict(previous_source.get("native_progression") or {})
    incoming_native_progression = dict(source.get("native_progression") or {})
    if existing_native_progression:
        merged_native_progression = dict(existing_native_progression)
        if incoming_native_progression.get("hp_baseline") and not merged_native_progression.get("hp_baseline"):
            merged_native_progression["hp_baseline"] = dict(incoming_native_progression.get("hp_baseline") or {})
        if incoming_native_progression.get("history"):
            merged_native_progression["history"] = [
                dict(entry) for entry in list(incoming_native_progression.get("history") or []) if isinstance(entry, dict)
            ]
        source["native_progression"] = merged_native_progression
    elif incoming_native_progression:
        source["native_progression"] = incoming_native_progression
    for field in ("source_path", "source_type", "imported_from"):
        if source.get(field):
            continue
        if previous_source.get(field):
            source[field] = previous_source.get(field)
    return source


def _has_native_progression_history(source_payload: dict[str, Any]) -> bool:
    native_progression = dict(source_payload.get("native_progression") or {})
    return bool(list(native_progression.get("history") or []))


def _preserve_existing_attack_or_equipment_overrides(
    imported_entries: list[dict[str, Any]],
    existing_entries: list[dict[str, Any]],
    *,
    key_builder,
    reimport: bool = True,
) -> list[dict[str, Any]]:
    matches = _match_import_overrides(imported_entries, existing_entries, key_builder, reimport=reimport)
    merged: list[dict[str, Any]] = []
    for entry, existing in zip(imported_entries, matches, strict=True):
        payload = dict(entry or {})
        if existing is not None:
            existing_id = str(existing.get("id") or "").strip()
            if existing_id:
                payload["id"] = existing_id
            if reimport:
                _preserve_retained_links(payload, existing)
            else:
                if existing.get("page_ref"):
                    payload["page_ref"] = _clone_link_payload(existing["page_ref"])
                    payload.pop("systems_ref", None)
                elif existing.get("systems_ref") and not payload.get("systems_ref"):
                    payload["systems_ref"] = dict(existing["systems_ref"])
            if existing.get("page_ref"):
                existing_name = str(existing.get("name") or "").strip()
                if existing_name:
                    payload["name"] = existing_name
        merged.append(payload)
    return merged


def _preserve_existing_spell_overrides(
    imported_spells: list[dict[str, Any]],
    existing_spells: list[dict[str, Any]],
    *,
    reimport: bool = True,
) -> list[dict[str, Any]]:
    matches = _match_import_overrides(imported_spells, existing_spells, _spell_match_keys, reimport=reimport)
    merged: list[dict[str, Any]] = []
    for spell, existing in zip(imported_spells, matches, strict=True):
        payload = dict(spell or {})
        if existing is not None:
            existing_id = str(existing.get("id") or "").strip()
            if existing_id:
                payload["id"] = existing_id
            if reimport:
                _preserve_retained_links(payload, existing)
            else:
                if existing.get("page_ref"):
                    payload["page_ref"] = _clone_link_payload(existing["page_ref"])
                if existing.get("systems_ref") and not payload.get("systems_ref"):
                    payload["systems_ref"] = dict(existing["systems_ref"])
            if existing.get("page_ref"):
                existing_name = str(existing.get("name") or "").strip()
                if existing_name:
                    payload["name"] = existing_name
        merged.append(payload)
    return merged


def _preserve_existing_feature_overrides(
    imported_features: list[dict[str, Any]],
    existing_features: list[dict[str, Any]],
    *,
    reimport: bool = True,
) -> tuple[list[dict[str, Any]], dict[str, str]]:
    matches = _match_import_overrides(imported_features, existing_features, _feature_match_keys, reimport=reimport)
    tracker_id_map: dict[str, str] = {}
    merged: list[dict[str, Any]] = []
    for feature, existing in zip(imported_features, matches, strict=True):
        payload = dict(feature or {})
        if existing is not None:
            existing_id = str(existing.get("id") or "").strip()
            if existing_id:
                payload["id"] = existing_id
            if reimport:
                _preserve_retained_links(payload, existing)
            else:
                if existing.get("page_ref") and not payload.get("page_ref"):
                    payload["page_ref"] = _clone_link_payload(existing["page_ref"])
                if existing.get("systems_ref") and not payload.get("systems_ref"):
                    payload["systems_ref"] = dict(existing["systems_ref"])
            old_tracker_ref = str(existing.get("tracker_ref") or "").strip()
            new_tracker_ref = str(payload.get("tracker_ref") or "").strip()
            if old_tracker_ref:
                payload["tracker_ref"] = old_tracker_ref
                if new_tracker_ref and reimport:
                    if tracker_id_map.setdefault(new_tracker_ref, old_tracker_ref) != old_tracker_ref:
                        raise CharacterImportError("Reimport would assign one tracker to different retained trackers.")
                elif new_tracker_ref and new_tracker_ref != old_tracker_ref:
                    tracker_id_map[new_tracker_ref] = old_tracker_ref
        merged.append(payload)
    return merged, tracker_id_map


def _preserve_existing_resource_template_overrides(
    imported_templates: list[dict[str, Any]],
    existing_templates: list[dict[str, Any]],
    *,
    tracker_id_map: dict[str, str],
    reimport: bool = True,
) -> list[dict[str, Any]]:
    remapped = [dict(template or {}) for template in imported_templates]
    for payload in remapped:
        template_id = str(payload.get("id") or "").strip()
        if template_id in tracker_id_map:
            payload["id"] = tracker_id_map[template_id]
    matches = _match_import_overrides(remapped, existing_templates, _resource_template_match_keys, reimport=reimport)
    merged: list[dict[str, Any]] = []
    for payload, existing in zip(remapped, matches, strict=True):
        if existing is not None:
            existing_id = str(existing.get("id") or "").strip()
            if existing_id:
                payload["id"] = existing_id
        merged.append(payload)
    return merged


def _assign_missing_imported_ids(payload: dict[str, Any]) -> dict[str, Any]:
    definition = dict(payload or {})
    attacks: list[dict[str, Any]] = []
    for attack in list(definition.get("attacks") or []):
        attack_payload = dict(attack or {})
        if not str(attack_payload.get("id") or "").strip():
            attack_identity = "|".join(str(part) for part in (_attack_match_keys(attack_payload)[:1] or [attack_payload.get("name")]))
            attack_payload["id"] = _hash_import_identity("imported-attack", attack_identity)
        attacks.append(attack_payload)
    definition["attacks"] = attacks

    equipment_catalog: list[dict[str, Any]] = []
    for item in list(definition.get("equipment_catalog") or []):
        item_payload = dict(item or {})
        if not str(item_payload.get("id") or "").strip():
            item_identity = "|".join(str(part) for part in (_equipment_match_keys(item_payload)[:1] or [item_payload.get("name")]))
            item_payload["id"] = _hash_import_identity("imported-item", item_identity)
        equipment_catalog.append(item_payload)
    definition["equipment_catalog"] = equipment_catalog

    features: list[dict[str, Any]] = []
    for feature in list(definition.get("features") or []):
        feature_payload = dict(feature or {})
        if not str(feature_payload.get("id") or "").strip():
            feature_identity = "|".join(str(part) for part in _feature_match_keys(feature_payload)[:1])
            feature_payload["id"] = _hash_import_identity("imported-feature", feature_identity)
        features.append(feature_payload)
    definition["features"] = features

    spellcasting = dict(definition.get("spellcasting") or {})
    spells: list[dict[str, Any]] = []
    for spell in list(spellcasting.get("spells") or []):
        spell_payload = dict(spell or {})
        if not str(spell_payload.get("id") or "").strip():
            spell_identity = "|".join(str(part) for part in (_spell_match_keys(spell_payload)[:1] or [spell_payload.get("name")]))
            spell_payload["id"] = _hash_import_identity("imported-spell", spell_identity)
        spells.append(spell_payload)
    spellcasting["spells"] = spells
    definition["spellcasting"] = spellcasting

    resource_templates: list[dict[str, Any]] = []
    for template in list(definition.get("resource_templates") or []):
        template_payload = dict(template or {})
        if not str(template_payload.get("id") or "").strip():
            template_identity = "|".join(str(part) for part in _resource_template_match_keys(template_payload)[:1])
            template_payload["id"] = _hash_import_identity("imported-resource", template_identity)
        resource_templates.append(template_payload)
    definition["resource_templates"] = resource_templates
    return definition


def _native_import_retention_rows(imported, existing):
    """Select original observations, never imported decision authority."""
    from .character_spell_grants import (
        GrantContractError, has_native_grants, publication_identity,
        validate_native_grant_model, native_class_choice_rows, canonical_digest,
        is_confirmed_native_grant_custody,
    )
    from .character_source_repair import load_verified_numeric_actions
    from .character_source_authority import class_choice_retention_ids

    if not has_native_grants(existing):
        return None
    try:
        model = validate_native_grant_model(existing)
        witnesses = load_verified_numeric_actions(existing.campaign_slug, existing.character_slug, strict=True)
        if not any(is_confirmed_native_grant_custody(witness, existing) for witness in witnesses):
            raise CharacterImportError("Native grant ownership needs confirmed custody before reimport.")
        if has_native_grants(imported):
            validate_native_grant_model(imported)
            if (imported.source["native_acquisitions"] != existing.source["native_acquisitions"]
                    or imported.spellcasting["native_spell_grants"] != model):
                raise CharacterImportError("Reimport cannot replace native grant ownership.")
        if (imported.campaign_slug != existing.campaign_slug
                or imported.character_slug != existing.character_slug
                or imported.system != existing.system
                or _resolve_native_character_level(imported) < _resolve_native_character_level(existing)):
            raise CharacterImportError("Native grant reimport requires the same Character at the same or a later level.")

        previous_classes = ensure_profile_class_rows(existing.profile)
        incoming_classes = ensure_profile_class_rows(imported.profile)
        previous_ids = [row.get("row_id") for row in previous_classes]
        incoming_ids = [row.get("row_id") for row in incoming_classes]
        if (not all(previous_ids) or len(set(previous_ids)) != len(previous_ids)
                or not all(incoming_ids) or len(set(incoming_ids)) != len(incoming_ids)):
            raise CharacterImportError("Native grant class ownership is ambiguous.")
        for previous in previous_classes:
            matches = [row for row in incoming_classes if row.get("row_id") == previous.get("row_id")]
            if len(matches) != 1:
                raise CharacterImportError("Reimport cannot remap or delete a native class owner.")
            for name_key, ref_key in (("class_name", "systems_ref"), ("subclass_name", "subclass_ref")):
                incoming_ref = matches[0].get(ref_key)
                if incoming_ref and incoming_ref != previous.get(ref_key):
                    raise CharacterImportError("Reimport changed a native class publication.")
                if not incoming_ref and (_normalize_import_match_text(matches[0].get(name_key))
                        != _normalize_import_match_text(previous.get(name_key))):
                    raise CharacterImportError("Reimport cannot remap a native class owner by position or title.")

        rows = list(native_class_choice_rows(existing).values())
        if any(type(row.get("id")) is not str or not row["id"] for row in rows):
            raise CharacterImportError("Native spell observation identity is malformed.")
        protected_ids = set(class_choice_retention_ids(existing))
        protected_ids.update(edge["old_spell_id"] for edge in model["migration_edges"])
        protected_rows = []
        for row in rows:
            overlaps = any(row.get("class_row_id") == grant["class_row_id"]
                and row.get("systems_ref") and publication_identity(row["systems_ref"]) == publication_identity(grant["spell_ref"])
                for grant in model["occurrences"])
            if overlaps or row["id"] in protected_ids:
                if (row.get("spell_source_row_id") or type(row.get("class_row_id")) is not str
                        or row.get("class_row_id") not in previous_ids):
                    raise CharacterImportError("Native spell decision has no exact class owner.")
                # Retaining an observation is not a new decision or a claim of
                # current usability. Unresolved ordinary rows and their exact
                # markers must survive just like confirmed active/retired rows.
                protected_rows.append(deepcopy(row))
        protected_ids = {row["id"] for row in protected_rows}
        publications = [(row["class_row_id"], canonical_digest(publication_identity(row["systems_ref"])))
                        for row in protected_rows if row.get("systems_ref")]
        if len(publications) != len(set(publications)):
            raise CharacterImportError("Native class spell ownership is ambiguous.")
        incoming_rows = list(imported.spellcasting.get("spells") or [])
        for row in incoming_rows:
            if not isinstance(row, dict):
                raise CharacterImportError("Imported spell identity is malformed.")
            if "native_class_choice_state" in row:
                matches = [old for old in protected_rows if old["id"] == row.get("id")]
                if (len(matches) != 1 or "native_class_choice_state" not in matches[0]
                        or row["native_class_choice_state"] != matches[0]["native_class_choice_state"]):
                    raise CharacterImportError("An import cannot select or reactivate a native spell choice.")
        for original in protected_rows:
            identity_keys = set(_spell_match_keys(original))
            matches = [row for row in incoming_rows
                       if row.get("id") == original["id"] or identity_keys.intersection(_spell_match_keys(row))]
            if len(matches) > 1:
                raise CharacterImportError("Imported native spell identity is ambiguous.")
            if matches:
                incoming = matches[0]
                if (incoming.get("class_row_id") != original.get("class_row_id")
                        or incoming.get("spell_source_row_id")
                        or incoming.get("id") and incoming["id"] != original["id"]
                        or incoming.get("systems_ref") and incoming["systems_ref"] != original.get("systems_ref")
                        or incoming.get("page_ref") and incoming["page_ref"] != original.get("page_ref")):
                    raise CharacterImportError("Imported native spell identity was remapped.")
        return model, protected_rows, protected_ids
    except (GrantContractError, KeyError, TypeError, ValueError) as exc:
        raise CharacterImportError("Native grant observations need source review before reimport.") from exc


def _retain_native_import_observations(candidate, existing, retention):
    if retention is None:
        return candidate
    from .character_spell_grants import publication_identity, validate_native_grant_model

    model, protected_rows, protected_ids = retention
    payload = deepcopy(candidate.to_dict())
    features = list(payload.get("features") or [])
    for owner in existing.source["native_acquisitions"]["owners"]:
        matches = [row for row in features if isinstance(row, dict) and row.get("id") == owner["owner_id"]]
        if (len(matches) != 1 or not matches[0].get("systems_ref")
                or publication_identity(matches[0]["systems_ref"]) != publication_identity(owner["source_ref"])):
            raise CharacterImportError("Reimport cannot delete or remap a native feature owner.")
    spells = list(payload.get("spellcasting", {}).get("spells") or [])
    for original in protected_rows:
        identity_keys = set(_spell_match_keys(original))
        matches = [row for row in spells if isinstance(row, dict)
                   and (row.get("id") == original["id"] or identity_keys.intersection(_spell_match_keys(row)))]
        if len(matches) > 1:
            raise CharacterImportError("Reimport has ambiguous native spell observations.")
        if matches:
            match = matches[0]
            if (match.get("id") != original["id"]
                    or match.get("class_row_id") != original.get("class_row_id")
                    or match.get("spell_source_row_id")
                    or match.get("systems_ref") != original.get("systems_ref")
                    or match.get("page_ref") != original.get("page_ref")):
                raise CharacterImportError("Reimport cannot remap a native spell decision.")
            spells[spells.index(match)] = deepcopy(original)
        else:
            # Absence in a sheet is not a new management decision. Retain the
            # exact observation, including preparation and unknown raw keys.
            spells.append(deepcopy(original))
    source = dict(payload.get("source") or {})
    source["native_acquisitions"] = deepcopy(existing.source["native_acquisitions"])
    target_ids = {"spell_choice:" + row_id for row_id in protected_ids}
    source["source_authorizations"] = [row for row in list(source.get("source_authorizations") or [])
        if not (isinstance(row, dict) and row.get("target_kind") == "spell_choice")]
    source["source_authorizations"].extend(deepcopy([row for row in list(existing.source.get("source_authorizations") or [])
        if isinstance(row, dict) and row.get("target_kind") == "spell_choice" and row.get("target_id") in target_ids]))
    payload["source"] = source
    payload["spellcasting"]["spells"] = spells
    payload["spellcasting"]["native_spell_grants"] = deepcopy(model)
    retained = CharacterDefinition.from_dict(payload)
    validate_native_grant_model(retained)
    return retained


def converge_imported_definition(
    definition: CharacterDefinition,
    *,
    existing_definition: CharacterDefinition | None = None,
    item_catalog: dict[str, Any] | None = None,
    spell_catalog: dict[str, Any] | None = None,
    systems_service: Any | None = None,
    campaign_page_records: list[Any] | None = None,
    resolved_class: Any | None = None,
    resolved_subclass: Any | None = None,
    resolved_species: Any | None = None,
    resolved_background: Any | None = None,
    reimport: bool = False,
    markdown_reimport: bool = False,
) -> CharacterDefinition:
    if existing_definition is not None and isinstance(existing_definition.source.get("native_reconstruction"), dict):
        # A sheet reimport is new import evidence, not permission to replace a
        # target-authenticated native foundation with uploaded proof/history.
        # Retain exact same-owner mechanical rows and current prepared marks.
        payload = definition.to_dict()
        retained = existing_definition.to_dict()
        for name in ("source", "stats", "skills", "proficiencies", "attacks", "features",
                     "spellcasting", "equipment_catalog", "resource_templates"):
            payload[name] = deepcopy(retained[name])
        profile = deepcopy(retained["profile"])
        for key, value in payload.get("profile", {}).items():
            if key not in profile:
                profile[key] = deepcopy(value)
        payload["profile"] = profile
        payload["reference_notes"] = {**dict(payload.get("reference_notes") or {}),
                                      **deepcopy(retained.get("reference_notes") or {})}
        payload["campaign_slug"], payload["character_slug"] = existing_definition.campaign_slug, existing_definition.character_slug
        return CharacterDefinition.from_dict(payload)
    native_retention = (_native_import_retention_rows(definition, existing_definition)
                        if existing_definition is not None else None)
    if existing_definition is not None and not markdown_reimport:
        definition = _merge_existing_native_managed_overlays(
            definition,
            existing_definition,
        )
    normalized_definition = normalize_definition_to_native_model(
        definition,
        item_catalog=item_catalog,
        spell_catalog=spell_catalog,
        systems_service=systems_service,
        campaign_page_records=campaign_page_records,
        resolved_class=resolved_class,
        resolved_subclass=resolved_subclass,
        resolved_species=resolved_species,
        resolved_background=resolved_background,
    )
    if existing_definition is None:
        return CharacterDefinition.from_dict(
            _assign_missing_imported_ids(normalized_definition.to_dict())
        )

    normalized_existing = normalize_definition_to_native_model(
        existing_definition,
        item_catalog=item_catalog,
        spell_catalog=spell_catalog,
        systems_service=systems_service,
        campaign_page_records=campaign_page_records,
    )
    payload = normalized_definition.to_dict()
    existing_payload = normalized_existing.to_dict()

    payload["source"] = _preserve_existing_source_metadata(
        dict(payload.get("source") or {}),
        dict(existing_payload.get("source") or {}),
    )

    if (
        _has_native_progression_history(dict(existing_payload.get("source") or {}))
        and _resolve_native_character_level(normalized_definition) < _resolve_native_character_level(normalized_existing)
    ):
        for field in (
            "profile",
            "stats",
            "skills",
            "proficiencies",
            "attacks",
            "features",
            "spellcasting",
            "equipment_catalog",
            "reference_notes",
            "resource_templates",
        ):
            payload[field] = deepcopy(existing_payload.get(field))
        return CharacterDefinition.from_dict(_assign_missing_imported_ids(payload))

    payload["profile"] = _preserve_existing_profile_refs(
        dict(payload.get("profile") or {}),
        dict(existing_payload.get("profile") or {}),
        reimport=reimport,
    )
    if not markdown_reimport:
        payload["attacks"] = _preserve_existing_attack_or_equipment_overrides(
            list(payload.get("attacks") or []),
            list(existing_payload.get("attacks") or []),
            key_builder=_attack_match_keys,
            reimport=reimport,
        )
        payload["equipment_catalog"] = _preserve_existing_attack_or_equipment_overrides(
            list(payload.get("equipment_catalog") or []),
            list(existing_payload.get("equipment_catalog") or []),
            key_builder=_equipment_match_keys,
            reimport=reimport,
        )
        payload["features"], tracker_id_map = _preserve_existing_feature_overrides(
            list(payload.get("features") or []),
            list(existing_payload.get("features") or []),
            reimport=reimport,
        )
        payload["resource_templates"] = _preserve_existing_resource_template_overrides(
            list(payload.get("resource_templates") or []),
            list(existing_payload.get("resource_templates") or []),
            tracker_id_map=tracker_id_map,
            reimport=reimport,
        )
        spellcasting = dict(payload.get("spellcasting") or {})
        existing_spellcasting = dict(existing_payload.get("spellcasting") or {})
        spellcasting["spells"] = _preserve_existing_spell_overrides(
            list(spellcasting.get("spells") or []),
            list(existing_spellcasting.get("spells") or []),
            reimport=reimport,
        )
        payload["spellcasting"] = spellcasting
    renormalized = normalize_definition_to_native_model(
        CharacterDefinition.from_dict(payload),
        item_catalog=item_catalog,
        spell_catalog=spell_catalog,
        systems_service=systems_service,
        campaign_page_records=campaign_page_records,
        resolved_class=resolved_class,
        resolved_subclass=resolved_subclass,
        resolved_species=resolved_species,
        resolved_background=resolved_background,
    )
    renormalized_payload = renormalized.to_dict()
    renormalized_payload["source"] = _preserve_existing_source_metadata(
        dict(renormalized_payload.get("source") or {}),
        dict(existing_payload.get("source") or {}),
    )
    return _retain_native_import_observations(
        CharacterDefinition.from_dict(_assign_missing_imported_ids(renormalized_payload)),
        existing_definition, native_retention,
    )


def reconcile_imported_state(
    definition: CharacterDefinition,
    existing_state: dict[str, Any],
    *,
    previous_definition: CharacterDefinition | None = None,
    source_authority: Any | None = None,
) -> dict[str, Any]:
    from .committed_publication import active
    from .system_policy import is_dnd_5e_system
    if active() and is_dnd_5e_system(definition.system) and source_authority is None:
        raise CharacterImportError(
            "Reimport needs current Character numeric source proof. Repair source links and retry."
        )
    previous_resource_ids = {
        str(template.get("id") or "").strip()
        for template in list((previous_definition.resource_templates if previous_definition is not None else []) or [])
        if str(template.get("id") or "").strip()
    }
    current_resource_ids = {
        str(template.get("id") or "").strip()
        for template in list(definition.resource_templates or [])
        if str(template.get("id") or "").strip()
    }
    return merge_state_with_definition(
        definition, existing_state, source_authority=source_authority,
        removed_resource_ids=previous_resource_ids - current_resource_ids,
    )


def _database_file_digests(paths: tuple[Path, ...]) -> tuple[str | None, ...]:
    digests = []
    for path in paths:
        try:
            with path.open("rb") as source:
                digests.append(file_digest(source, "sha256").hexdigest())
        except FileNotFoundError:
            digests.append(None)
    return tuple(digests)


def copy_verified_sqlite_inputs(
    database: Path, copied_database: Path, *, allow_rollback_journal: bool,
) -> None:
    """Copy stable database and recovery bytes before opening SQLite."""
    suffixes = ("", "-wal", "-journal")
    paths = tuple(Path(f"{database}{suffix}") for suffix in suffixes)
    copies = tuple(Path(f"{copied_database}{suffix}") for suffix in suffixes)
    expected = _database_file_digests(paths)
    if expected[0] is None:
        raise CharacterImportError("The Character source database changed. Resolve the sheet again.")
    if not allow_rollback_journal and expected[-1] not in (None, sha256(b"").hexdigest()):
        raise CharacterImportError("The Character source database has a rollback journal. Use a stable database copy.")
    for path, copied, digest in zip(paths, copies, expected, strict=True):
        if digest is not None:
            copyfile(path, copied)
    if _database_file_digests(copies) != expected or _database_file_digests(paths) != expected:
        raise CharacterImportError("The Character source database changed. Resolve the sheet again.")


def _markdown_import_source_config(
    campaigns_dir: Path, database: Path, campaign_slug: str,
) -> CampaignCharacterConfig:
    """Resolve configured paths without touching the installed SQLite files."""
    if database.exists():
        database = database.resolve()
        try:
            with TemporaryDirectory(prefix="cpw-import-settings-") as directory:
                copied_database = Path(directory) / database.name
                copy_verified_sqlite_inputs(database, copied_database, allow_rollback_journal=True)
                with closing(sqlite3.connect(copied_database)) as connection:
                    connection.row_factory = sqlite3.Row
                    connection.execute("BEGIN")
                    if connection.execute(
                        "SELECT 1 FROM main.sqlite_schema WHERE name IN "
                        "('schema_migrations', 'committed_source_activation') LIMIT 1"
                    ).fetchone():
                        return load_campaign_character_config(campaigns_dir, campaign_slug, connection=connection)
        except (OSError, sqlite3.Error) as exc:
            raise CharacterImportError("Could not read stable campaign settings for Character import.") from exc

    # Fresh or unversioned legacy installations still load campaign.yaml.
    # The writable importer checks the resulting config again after migration.
    return load_campaign_character_file_config(campaigns_dir, campaign_slug)


def import_character(
    project_root: Path,
    campaign_slug: str,
    source_arg: str,
    *,
    character_slug: str | None = None,
) -> CharacterImportResult:
    from .app import create_app

    app = create_app()
    campaigns_dir = Path(app.config["CAMPAIGNS_DIR"])
    source_path = Path(source_arg)
    source_config = None
    if not source_path.is_absolute() or not source_path.exists():
        source_config = _markdown_import_source_config(campaigns_dir, Path(app.config["DB_PATH"]), campaign_slug)
        source_path = resolve_source_path(source_config, source_arg)
    definition, import_metadata = _parse_markdown_character_sheet(
        campaign_slug, source_path, source_path.read_text(encoding="utf-8"), character_slug=character_slug,
    )

    with app.app_context():
        init_database()
        config = load_campaign_character_config(campaigns_dir, campaign_slug)
        from .system_policy import character_mechanics_paused, XIANXIA_MECHANICS_PAUSED_MESSAGE

        if character_mechanics_paused(config.system):
            raise CharacterImportError(XIANXIA_MECHANICS_PAUSED_MESSAGE)
        if source_config is not None and (source_config.source_root, source_config.source_glob) != (
            config.source_root, config.source_glob,
        ):
            raise CharacterImportError("The campaign's Character source settings changed. Resolve the sheet again.")
        return publish_imported_character(app, config, definition, import_metadata, operation_kind="markdown_import")


def read_pdf_import_configuration(
    campaign_slug: str, connection: sqlite3.Connection,
) -> tuple[tuple[str, int | None, str], bytes | None]:
    """Read the current config authority without using the repository reload cache."""
    from flask import current_app
    from .committed_publication import active, config

    if active(connection):
        source, _ = config(campaign_slug, connection=connection)
        return ("committed", source["revision"], source["primary_sha256"]), None
    try:
        path = resolve_character_path(Path(current_app.config["CAMPAIGNS_DIR"]), campaign_slug, "campaign.yaml")
        settings = path.read_bytes()
    except (CharacterPathSafetyError, OSError) as exc:
        raise CharacterImportError("The campaign settings are unavailable for PDF import.") from exc
    return ("legacy", None, sha256(settings).hexdigest()), settings


@dataclass(frozen=True, slots=True)
class PdfImportSourceBasis:
    campaign_slug: str
    systems_revision: str
    configuration: tuple[str, int | None, str]

    @classmethod
    def read(cls, campaign_slug: str, connection: sqlite3.Connection) -> PdfImportSourceBasis:
        from .auth import get_systems_service

        configuration, _ = read_pdf_import_configuration(campaign_slug, connection)
        revision = get_systems_service().store.get_durable_revision(connection=connection)
        return cls(campaign_slug, revision, configuration)


def require_current_pdf_import_sources(
    operation_kind: str,
    campaign_slug: str,
    basis: PdfImportSourceBasis | None,
    connection: sqlite3.Connection,
) -> None:
    if operation_kind != "pdf_import":
        return
    if type(basis) is not PdfImportSourceBasis or basis != PdfImportSourceBasis.read(campaign_slug, connection):
        raise CharacterImportError("Systems sources changed during PDF import. Review the source sheet again.")


def publish_imported_character(
    app: Any,
    config: CampaignCharacterConfig,
    definition: CharacterDefinition,
    import_metadata: CharacterImportMetadata,
    *,
    operation_kind: str,
    pdf_source_basis: PdfImportSourceBasis | None = None,
    systems_service=None,
) -> CharacterImportResult:
    """Admit one target and hand its exact preimage to the publication owner."""
    from .committed_publication import active

    campaign_slug, character_slug = definition.campaign_slug, definition.character_slug
    if campaign_slug != config.campaign_slug:
        raise CharacterImportError("Character campaign must match the import target.")
    if definition.system != config.system:
        raise CharacterImportError("Character ruleset must match its campaign.")
    try:
        character_dir = resolve_character_path(config.characters_dir, character_slug)
    except CharacterPathSafetyError as exc:
        raise CharacterImportError(str(exc)) from exc
    require_current_pdf_import_sources(operation_kind, campaign_slug, pdf_source_basis, get_db())
    coordinator = app.extensions["character_publication_coordinator"]
    coordinator.recover_key(campaign_slug, character_slug)
    activated = active()
    repository = app.extensions["character_repository"]
    prior_record = repository.get_character(campaign_slug, character_slug, initialize_missing_state=False)
    state_store = app.extensions["character_state_store"]
    existing_state = state_store.get_state(campaign_slug, character_slug)
    if activated:
        definition_exists = import_exists = prior_record is not None
    else:
        definition_exists = (character_dir / "definition.yaml").exists()
        import_exists = (character_dir / "import.yaml").exists()
    evidence = definition_exists, import_exists, existing_state is not None
    if evidence not in {(False, False, False), (True, True, True)} or (definition_exists and prior_record is None):
        raise CharacterImportError(
            "The character target is incomplete or its import identity differs and requires repair before import."
        )

    if operation_kind == "markdown_import":
        if prior_record is not None:
            definition = _merge_markdown_reimport(definition, prior_record.definition)
        definition = normalize_definition_to_native_model(definition)

    definition = converge_imported_definition(
        definition,
        existing_definition=prior_record.definition if prior_record is not None else None,
        systems_service=systems_service if systems_service is not None else app.extensions["systems_service"],
        campaign_page_records=list(app.extensions["campaign_page_store"].list_page_records(campaign_slug)),
        reimport=True,
        markdown_reimport=operation_kind == "markdown_import" and prior_record is not None,
    )
    if prior_record is None:
        coordinator.create(
            definition, import_metadata, build_initial_state(definition), operation_kind=operation_kind,
            pdf_source_basis=pdf_source_basis,
        )
    else:
        profile = dict(definition.profile)
        retained_profile = prior_record.definition.profile
        for field in ("portrait_asset_ref", "portrait_alt", "portrait_caption"):
            if field in retained_profile:
                profile[field] = retained_profile[field]
            else:
                profile.pop(field, None)
        definition = replace(definition, profile=profile)
        try:
            current_state = prior_record.state_record.state
            reimport_authority = (
                coordinator.numeric_authority_provider(prior_record, definition)
                if activated and coordinator.numeric_authority_provider is not None else None
            )
            desired_state = reconcile_imported_state(
                definition, current_state,
                previous_definition=prior_record.definition, source_authority=reimport_authority,
            )
            if reimport_authority is not None and desired_state != current_state:
                # The publication proof is bound to the reconciled state,
                # including any changes to catalog metadata mirrored there.
                reconciled_authority = coordinator.numeric_authority_provider(prior_record, definition, desired_state)
                if (reconciled_authority is None
                        or reconciled_authority.source_snapshot_digest != reimport_authority.source_snapshot_digest):
                    raise CharacterImportError("Character source changed during reimport. Inspect the Character and retry.")
                reimport_authority = reconciled_authority
        except ValueError as exc:
            raise CharacterImportError(
                "Reimport needs current Character source or state repair. Inspect the Character and repair the affected source links before retrying."
            ) from exc
        coordinator.update(
            prior_record, definition, import_metadata, desired_state,
            expected_revision=prior_record.state_record.revision, updated_by_user_id=None,
            operation_kind=operation_kind, reconcile_reimport_state=activated,
            reimport_source_authority=reimport_authority, pdf_source_basis=pdf_source_basis,
        )
    return CharacterImportResult(definition, import_metadata, character_dir, state_created=prior_record is None)


def command_search(project_root: Path, args: argparse.Namespace) -> int:
    campaigns_dir = project_root / "campaigns"
    config = load_campaign_character_config(campaigns_dir, args.campaign)
    query = args.query.strip().lower()
    matches: list[Path] = []
    for source_path in iter_character_source_files(config):
        relative_path = source_path.relative_to(config.source_root).as_posix()
        if not query or query in relative_path.lower() or query in source_path.stem.lower():
            matches.append(source_path)
    for match in matches[: args.limit]:
        print(match.relative_to(config.source_root).as_posix())
    if not matches:
        print(f"No character sheets matched '{args.query}'.")
    return 0


def command_import(project_root: Path, args: argparse.Namespace) -> int:
    result = import_character(
        project_root,
        args.campaign,
        args.source,
        character_slug=args.character_slug,
    )
    print(f"Imported: {result.definition.name}")
    print(f"Character slug: {result.definition.character_slug}")
    print(f"Definition: {result.character_dir / 'definition.yaml'}")
    print(f"Import metadata: {result.character_dir / 'import.yaml'}")
    print(f"State initialized: {'yes' if result.state_created else 'already existed'}")
    if result.import_metadata.warnings:
        print("Warnings:")
        for warning in result.import_metadata.warnings:
            print(f"  - {warning}")
    return 0


def command_pdf_pilot(project_root: Path, args: argparse.Namespace) -> int:
    from .character_pdf_importer import run_pdf_pilot

    if args.output_dir == "":
        raise CharacterImportError("The PDF pilot output directory cannot be empty.")
    result = run_pdf_pilot(
        project_root,
        args.campaign,
        Path(args.pdf_path),
        character_slug=args.character_slug,
        output_dir=Path(args.output_dir) if args.output_dir else None,
    )
    print(f"Pilot draft: {result.definition.name}")
    print(f"Character slug: {result.definition.character_slug}")
    print(f"Output directory: {result.output_dir}")
    print(f"Fields: {result.fields_path}")
    print(f"Synthetic markdown: {result.synthetic_markdown_path}")
    print(f"Definition draft: {result.definition_path}")
    print(f"Systems links: {result.systems_links_path}")
    print(f"Report: {result.report_path}")
    if result.import_metadata.warnings:
        print("Warnings:")
        for warning in result.import_metadata.warnings:
            print(f"  - {warning}")
    return 0


def command_pdf_import(project_root: Path, args: argparse.Namespace) -> int:
    from .character_pdf_importer import import_pdf_character

    result = import_pdf_character(
        project_root,
        args.campaign,
        Path(args.pdf_path),
        character_slug=args.character_slug,
    )
    print(f"Imported PDF character: {result.definition.name}")
    print(f"Character slug: {result.definition.character_slug}")
    print(f"Definition: {result.character_dir / 'definition.yaml'}")
    print(f"Import metadata: {result.character_dir / 'import.yaml'}")
    print(f"State initialized: {'yes' if result.state_created else 'already existed'}")
    if result.import_metadata.warnings:
        print("Warnings:")
        for warning in result.import_metadata.warnings:
            print(f"  - {warning}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Search and import campaign character sheets into structured definition files."
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    search_parser = subparsers.add_parser("search", help="Search configured character-sheet sources.")
    search_parser.add_argument("campaign", help="Campaign slug, for example linden-pass")
    search_parser.add_argument("query", help="Search text for a character sheet path or title fragment")
    search_parser.add_argument("--limit", type=int, default=15, help="Maximum results to print")

    import_parser = subparsers.add_parser("import", help="Import one character sheet into structured records.")
    import_parser.add_argument("campaign", help="Campaign slug, for example linden-pass")
    import_parser.add_argument("source", help="Source path or unique character title/path fragment")
    import_parser.add_argument("--character-slug", help="Override the generated character slug")

    pdf_pilot_parser = subparsers.add_parser(
        "pdf-pilot",
        help="Extract one flattened character-sheet PDF into local draft files and a Systems match report.",
    )
    pdf_pilot_parser.add_argument("campaign", help="Campaign slug, for example linden-pass")
    pdf_pilot_parser.add_argument("pdf_path", help="Path to a character-sheet PDF export")
    pdf_pilot_parser.add_argument("--character-slug", help="Override the generated character slug")
    pdf_pilot_parser.add_argument(
        "--output-dir",
        help="New directory for all draft files. Defaults to a unique directory under .local/character_pdf_pilots/.",
    )

    pdf_import_parser = subparsers.add_parser(
        "pdf-import",
        help="Import one character-sheet PDF into structured character files and initialize state.",
    )
    pdf_import_parser.add_argument("campaign", help="Campaign slug, for example linden-pass")
    pdf_import_parser.add_argument("pdf_path", help="Path to a character-sheet PDF export")
    pdf_import_parser.add_argument("--character-slug", help="Override the generated character slug")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    project_root = Path(__file__).resolve().parent.parent

    try:
        if args.command == "search":
            return command_search(project_root, args)
        if args.command == "import":
            return command_import(project_root, args)
        if args.command == "pdf-pilot":
            return command_pdf_pilot(project_root, args)
        if args.command == "pdf-import":
            return command_pdf_import(project_root, args)
    except CharacterImportError as error:
        print(error)
        return 1

    parser.error(f"Unhandled command: {args.command}")
    return 2
