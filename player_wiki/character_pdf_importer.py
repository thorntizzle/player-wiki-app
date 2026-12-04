from __future__ import annotations

import copy
import os
import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from uuid import uuid4

from pypdf import PdfReader
import yaml

from .character_importer import (
    CharacterImportError,
    PdfImportSourceBasis,
    converge_imported_definition,
    copy_verified_sqlite_inputs,
    parse_ability_scores,
    parse_character_sheet_text,
    parse_core_stats,
    parse_sheet_summary,
    publish_imported_character,
    read_pdf_import_configuration,
    render_character_yaml,
    require_current_pdf_import_sources,
    split_sections,
)
from .character_builder_equipment import _normalize_attack_payloads, _normalize_equipment_payloads
from .character_models import CharacterDefinition, CharacterImportMetadata
from .character_profile import ensure_profile_class_rows, sync_profile_class_summary
from .campaign_page_refresh import StaleCampaignRefreshPlan, ancestor_witnesses, validate_witnesses
from .character_path_safety import CharacterPathSafetyError, resolve_character_path, validate_character_slug
from .character_repository import campaign_character_config_from_settings, load_campaign_character_config
from .db import get_db
from .local_export_output import database_export_input_paths, export_destination, staged_export
from .repository import normalize_lookup
from .system_policy import (
    DND5E_CHARACTER_PDF_IMPORT_UNSUPPORTED_MESSAGE,
    default_systems_library_slug, normalize_system_code, supports_dnd5e_character_pdf_import,
)
from .systems_models import SystemsEntryRecord
from .systems_service import SystemsService

PDF_PARSER_VERSION = "2026-04-06.4"
BULLET_CHAR = "\u2022"
EN_DASH_CHAR = "\u2013"

ABILITY_FIELDS = (
    ("Strength", "STR", "STRmod", "ST Strength"),
    ("Dexterity", "DEX", "DEXmod", "ST Dexterity"),
    ("Constitution", "CON", "CONmod", "ST Constitution"),
    ("Intelligence", "INT", "INTmod", "ST Intelligence"),
    ("Wisdom", "WIS", "WISmod", "ST Wisdom"),
    ("Charisma", "CHA", "CHamod", "ST Charisma"),
)

SKILL_FIELDS = (
    ("Acrobatics", "AcrobaticsProf", "Acrobatics"),
    ("Animal Handling", "AnimalHandlingProf", "Animal"),
    ("Arcana", "ArcanaProf", "Arcana"),
    ("Athletics", "AthleticsProf", "Athletics"),
    ("Deception", "DeceptionProf", "Deception"),
    ("History", "HistoryProf", "History"),
    ("Insight", "InsightProf", "Insight"),
    ("Intimidation", "IntimidationProf", "Intimidation"),
    ("Investigation", "InvestigationProf", "Investigation"),
    ("Medicine", "MedicineProf", "Medicine"),
    ("Nature", "NatureProf", "Nature"),
    ("Perception", "PerceptionProf", "Perception"),
    ("Performance", "PerformanceProf", "Performance"),
    ("Persuasion", "PersuasionProf", "Persuasion"),
    ("Religion", "ReligionProf", "Religion"),
    ("Sleight of Hand", "SleightOfHandProf", "SleightofHand"),
    ("Stealth", "StealthProf", "Stealth"),
    ("Survival", "SurvivalProf", "Survival"),
)

MATCH_TYPE_ORDER = {
    "class": 0,
    "subclass": 1,
    "background": 2,
    "race": 3,
    "classfeature": 4,
    "subclassfeature": 5,
    "optionalfeature": 6,
    "feat": 7,
    "spell": 8,
    "item": 9,
    "action": 10,
}

TRACKER_LINE_PATTERN = re.compile(
    r"^\d+\s*/\s*(?:Short Rest|Long Rest)\b|^\w.+:\s*\d+\s*/\s*(?:Short Rest|Long Rest)\b|"
    r"^\w.+:\s*(?:\d+\s*)?(?:Action|Bonus Action|Reaction|Special)$",
    re.IGNORECASE,
)
NON_LINKABLE_FEATURE_TITLES = {"Hit Points", "Proficiencies", "Special"}


def ensure_campaign_supports_pdf_character_import(app, campaign_slug: str) -> None:
    campaign = app.extensions["repository_store"].get().get_campaign(campaign_slug)
    if campaign is None:
        raise CharacterImportError(f"Campaign not found: {campaign_slug}")
    if not supports_dnd5e_character_pdf_import(getattr(campaign, "system", "")):
        raise CharacterImportError(DND5E_CHARACTER_PDF_IMPORT_UNSUPPORTED_MESSAGE)


@dataclass(slots=True)
class CharacterPdfPilotResult:
    definition: CharacterDefinition
    import_metadata: CharacterImportMetadata
    output_dir: Path
    fields_path: Path
    synthetic_markdown_path: Path
    definition_path: Path
    systems_links_path: Path
    report_path: Path


@dataclass(slots=True)
class CharacterPdfArtifacts:
    field_values: dict[str, str]
    synthetic_markdown: str
    definition: CharacterDefinition
    import_metadata: CharacterImportMetadata
    systems_links: dict[str, Any]
    configured_database: Path
    source_roots: tuple[Path, ...]


@dataclass(slots=True)
class CharacterPdfImportResult:
    definition: CharacterDefinition
    import_metadata: CharacterImportMetadata
    character_dir: Path
    state_created: bool


def _clean_pdf_text(value: object | None) -> str:
    if value is None:
        return ""
    rendered = str(value).strip()
    if rendered == "/Off":
        return ""
    return rendered.replace("\r\n", "\n").replace("\r", "\n").strip()


def extract_pdf_annotation_fields(pdf_path: Path) -> dict[str, str]:
    reader = PdfReader(str(pdf_path))
    field_values: dict[str, str] = {}
    for page in reader.pages:
        annots_ref = page.get("/Annots")
        if annots_ref is None:
            continue
        annots = annots_ref.get_object()
        for annot_ref in annots:
            annot = annot_ref.get_object()
            name = _clean_pdf_text(annot.get("/T"))
            if not name:
                continue
            value = _clean_pdf_text(annot.get("/V"))
            if value:
                field_values[name] = value
    return field_values


def _render_markdown_table(headers: list[str], rows: list[list[str]]) -> str:
    lines = [
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
    ]
    for row in rows:
        lines.append("| " + " | ".join(cell.replace("\n", " ").strip() for cell in row) + " |")
    return "\n".join(lines)


def _series_values(field_values: dict[str, str], prefix: str) -> list[str]:
    items: list[tuple[int, str]] = []
    pattern = re.compile(rf"^{re.escape(prefix)}(\d+)$")
    for key, value in field_values.items():
        match = pattern.match(key)
        if match and value.strip():
            items.append((int(match.group(1)), value.strip()))
    return [value for _, value in sorted(items)]


def _normalize_source_header(value: str) -> str:
    return value.replace(f" {BULLET_CHAR} ", " - ").replace(EN_DASH_CHAR, "-").strip()


def _normalize_pdf_block_to_markdown(raw_text: str) -> str:
    lines: list[str] = []
    for raw_line in raw_text.splitlines():
        stripped = raw_line.strip()
        if not stripped:
            lines.append("")
            continue
        heading_match = re.match(r"^===\s*(.+?)\s*===$", stripped)
        if heading_match:
            lines.append(f"### {heading_match.group(1).title()}")
            continue
        if stripped.startswith("* "):
            lines.append(f"- {_normalize_source_header(stripped[2:])}")
            continue
        if stripped.startswith("| "):
            lines.append(f"- {_normalize_source_header(stripped[2:])}")
            continue
        lines.append(_normalize_source_header(stripped))
    return "\n".join(lines).strip()


def _parse_named_groups(raw_text: str) -> dict[str, str]:
    groups: dict[str, list[str]] = {}
    current: str | None = None
    for raw_line in raw_text.splitlines():
        stripped = raw_line.strip()
        heading_match = re.match(r"^===\s*(.+?)\s*===$", stripped)
        if heading_match:
            current = heading_match.group(1).strip().title()
            groups[current] = []
            continue
        if current is not None and stripped:
            groups[current].append(stripped)
    return {key: " ".join(value).strip() for key, value in groups.items()}


def _build_sheet_summary_section(field_values: dict[str, str]) -> str:
    rows = [
        ["Sheet Name", field_values.get("CharacterName", "")],
        ["Class & Level", field_values.get("CLASS  LEVEL", "")],
        ["Species", field_values.get("RACE", "")],
        ["Background", field_values.get("BACKGROUND", "")],
        ["Alignment", field_values.get("ALIGNMENT", "")],
        ["Experience", field_values.get("EXPERIENCE POINTS", "")],
        ["Size", field_values.get("SIZE", "")],
        ["Gender", field_values.get("GENDER", "")],
        ["Age", field_values.get("AGE", "")],
        ["Height", field_values.get("HEIGHT", "")],
        ["Weight", field_values.get("WEIGHT", "")],
        ["Eyes", field_values.get("EYES", "")],
        ["Hair", field_values.get("HAIR", "")],
        ["Skin", field_values.get("SKIN", "")],
        ["Faith", field_values.get("FAITH", "")],
    ]
    return _render_markdown_table(["Field", "Value"], rows)


def _build_core_stats_section(field_values: dict[str, str]) -> str:
    rows = [
        ["Armor Class", field_values.get("AC", "")],
        ["Initiative", field_values.get("Init", "")],
        ["Speed", field_values.get("Speed", "")],
        ["Max HP", field_values.get("MaxHP", "")],
        ["Proficiency Bonus", field_values.get("ProfBonus", "")],
        ["Passive Perception", field_values.get("Passive1", "")],
        ["Passive Insight", field_values.get("Passive2", "")],
        ["Passive Investigation", field_values.get("Passive3", "")],
    ]
    return _render_markdown_table(["Metric", "Value"], rows)


def _build_ability_scores_section(field_values: dict[str, str]) -> str:
    rows = [
        [
            ability,
            field_values.get(score_field, ""),
            field_values.get(mod_field, ""),
            field_values.get(save_field, ""),
        ]
        for ability, score_field, mod_field, save_field in ABILITY_FIELDS
    ]
    return _render_markdown_table(["Ability", "Score", "Modifier", "Save"], rows)


def _skill_proficiency_label(value: str) -> str:
    normalized = value.strip().lower()
    if normalized in {"p", BULLET_CHAR.lower()}:
        return "Proficient"
    if normalized in {"e", "expertise"}:
        return "Expertise"
    return "None"


def _build_skills_section(field_values: dict[str, str]) -> str:
    rows = [
        [skill_name, field_values.get(bonus_field, ""), _skill_proficiency_label(field_values.get(prof_field, ""))]
        for skill_name, prof_field, bonus_field in SKILL_FIELDS
    ]
    return _render_markdown_table(["Skill", "Bonus", "Proficiency"], rows)


def _build_proficiencies_section(field_values: dict[str, str]) -> str:
    raw_groups = _parse_named_groups(field_values.get("ProficienciesLang", ""))
    ordered = ("Armor", "Weapons", "Tools", "Languages")
    lines = [
        f"- {group}: {raw_groups.get(group, '')}"
        for group in ordered
    ]
    return "\n".join(lines)


def _lookup_field(field_values: dict[str, str], *candidates: str) -> str:
    for candidate in candidates:
        if candidate in field_values:
            return field_values[candidate]
    normalized_values = {normalize_lookup(key): value for key, value in field_values.items()}
    for candidate in candidates:
        value = normalized_values.get(normalize_lookup(candidate))
        if value is not None:
            return value
    return ""


def _build_attacks_section(field_values: dict[str, str]) -> str:
    rows: list[list[str]] = []
    for index in range(1, 7):
        name = _lookup_field(field_values, "Wpn Name" if index == 1 else f"Wpn Name {index}")
        if not name:
            continue
        rows.append(
            [
                name,
                _lookup_field(field_values, f"Wpn{index} AtkBonus"),
                _lookup_field(field_values, f"Wpn{index} Damage"),
                _lookup_field(field_values, f"Wpn Notes {index}"),
            ]
        )
    return _render_markdown_table(["Attack", "Hit", "Damage", "Notes"], rows)


def _build_features_section(field_values: dict[str, str]) -> str:
    combined = "\n\n".join(_series_values(field_values, "FeaturesTraits"))
    return _normalize_pdf_block_to_markdown(combined)


def _build_actions_section(field_values: dict[str, str]) -> str:
    combined = "\n\n".join(_series_values(field_values, "Actions"))
    return _normalize_pdf_block_to_markdown(combined)


def _build_personality_section(field_values: dict[str, str]) -> str:
    sections = [
        ("Personality Traits", field_values.get("PersonalityTraits", "")),
        ("Ideals", field_values.get("Ideals", "")),
        ("Bonds", field_values.get("Bonds", "")),
        ("Flaws", field_values.get("Flaws", "")),
        ("Allies And Organizations", field_values.get("AlliesOrganizations", "")),
        ("Appearance", field_values.get("Appearance", "")),
        ("Additional Notes", "\n\n".join(
            part for part in (field_values.get("AdditionalNotes1", ""), field_values.get("AdditionalNotes2", "")) if part
        )),
        ("Backstory", field_values.get("Backstory", "")),
    ]
    lines: list[str] = []
    for title, body in sections:
        lines.append(f"### {title}")
        lines.append(body.strip())
        lines.append("")
    return "\n".join(lines).strip()


def _build_spellcasting_section(field_values: dict[str, str]) -> str:
    summary_table = _render_markdown_table(
        ["Field", "Value"],
        [
            ["Spellcasting Class", _lookup_field(field_values, "spellCastingClass0", "SpellCastingClass0")],
            ["Spellcasting Ability", _lookup_field(field_values, "spellCastingAbility0", "SpellCastingAbility0")],
            ["Spell Save DC", _lookup_field(field_values, "spellSaveDC0", "SpellSaveDC0")],
            ["Spell Attack Bonus", _lookup_field(field_values, "spellAtkBonus0", "SpellAtkBonus0")],
        ],
    )
    slot_lines: list[str] = []
    for index in range(10):
        slot_header = _lookup_field(field_values, f"spellSlotHeader{index}", f"SpellSlotHeader{index}")
        if not slot_header:
            continue
        match = re.search(r"(?P<count>\d+)\s+Slots?\b", slot_header, re.IGNORECASE)
        if match:
            slot_lines.append(f"{match.group('count')} Slots")
    spell_rows: list[list[str]] = []
    for index in range(50):
        name = _lookup_field(field_values, f"spellName{index}", f"SpellName{index}")
        if not name:
            continue
        spell_rows.append(
            [
                name,
                _lookup_field(field_values, f"spellPrepared{index}", f"Prepared{index}"),
                _lookup_field(field_values, f"spellSaveHit{index}", f"SaveHit{index}"),
                _lookup_field(field_values, f"spellCastingTime{index}", f"CastingTime{index}"),
                _lookup_field(field_values, f"spellRange{index}", f"Range{index}"),
                _lookup_field(field_values, f"spellDuration{index}", f"Duration{index}"),
                _lookup_field(field_values, f"spellComponents{index}", f"Components{index}"),
                _lookup_field(field_values, f"spellSource{index}", f"SpellSource{index}", f"Source{index}"),
                _lookup_field(field_values, f"spellReference{index}", f"SpellReference{index}"),
            ]
        )
    parts = [summary_table, "", "### Slots"]
    if slot_lines:
        parts.extend(slot_lines)
    parts.extend(["", "### Spells"])
    if spell_rows:
        parts.append(
            _render_markdown_table(
                ["Spell", "Mark", "Save/Hit", "Time", "Range", "Duration", "Components", "Source", "Reference"],
                spell_rows,
            )
        )
    return "\n".join(parts).strip()


def _build_equipment_section(field_values: dict[str, str]) -> str:
    rows: list[list[str]] = []
    for index in range(50):
        name = field_values.get(f"Eq Name{index}", "")
        if not name:
            continue
        rows.append(
            [
                name,
                field_values.get(f"Eq Qty{index}", ""),
                field_values.get(f"Eq Weight{index}", ""),
            ]
        )
    return _render_markdown_table(["Item", "Qty", "Weight"], rows)


def build_pdf_character_markdown(field_values: dict[str, str]) -> str:
    sections = [
        ("Sheet Summary", _build_sheet_summary_section(field_values)),
        ("Defenses And Core Stats", _build_core_stats_section(field_values)),
        ("Ability Scores", _build_ability_scores_section(field_values)),
        ("Skills", _build_skills_section(field_values)),
        ("Proficiencies And Languages", _build_proficiencies_section(field_values)),
        ("Attacks And Cantrips", _build_attacks_section(field_values)),
        ("Features And Traits", _build_features_section(field_values)),
        ("Actions", _build_actions_section(field_values)),
        ("Personality And Story", _build_personality_section(field_values)),
        ("Spellcasting", _build_spellcasting_section(field_values)),
        ("Equipment", _build_equipment_section(field_values)),
    ]
    lines: list[str] = []
    for title, body in sections:
        lines.append(f"## {title}")
        lines.append(body.strip())
        lines.append("")
    return "\n".join(lines).strip() + "\n"


def _validate_pdf_character_fields(field_values: dict[str, str], markdown: str) -> None:
    summary = _build_sheet_summary_section(field_values)
    core_stats = _build_core_stats_section(field_values)
    ability_scores = _build_ability_scores_section(field_values)
    sections = split_sections(markdown, "##")
    # Primary evidence must come from mapped fields and survive the same
    # section and table parsing that constructs the import candidate.
    if (
        sections.get("Sheet Summary") == summary
        and sections.get("Defenses And Core Stats") == core_stats
        and sections.get("Ability Scores") == ability_scores
    ):
        profile = parse_sheet_summary(summary, warnings=[])
        stats = parse_core_stats(core_stats, warnings=[])
        scores = parse_ability_scores(ability_scores)
        if (
            any(row["level"] > 0 for row in profile.get("classes", []))
            or any((stats.get(key) or 0) > 0 for key in ("armor_class", "max_hp"))
            or any((row["score"] or 0) > 0 for row in scores.values())
        ):
            return
    raise CharacterImportError(
        "The PDF has no usable DND-5E character sheet fields. "
        "Export a filled sheet PDF with a class and level, Armor Class, maximum HP, or an ability score."
    )


def _preferred_item_aliases(name: str) -> list[str]:
    aliases = [name]
    if "," in name:
        parts = [part.strip() for part in name.split(",", 1)]
        if len(parts) == 2 and all(parts):
            aliases.append(f"{parts[1]} {parts[0]}")
    bonus_suffix_match = re.match(r"^(?P<base>.+?),\s*(?P<bonus>\+\d+)$", str(name or "").strip())
    if bonus_suffix_match:
        bonus_alias = f"{bonus_suffix_match.group('bonus')} {bonus_suffix_match.group('base').strip()}"
        if bonus_alias not in aliases:
            aliases.append(bonus_alias)
    alias_map = {
        "Chain Mail": "Chain Mail Armor",
        "Crossbow, Light": "Light Crossbow",
        "Crossbow Bolts": "Crossbow Bolts (20)",
        "Rope, Hempen (50 feet)": "Hempen Rope (50 feet)",
    }
    mapped = alias_map.get(name, "")
    if mapped:
        aliases.append(mapped)
    return [alias for alias in aliases if alias]


def _entry_sort_key(entry: SystemsEntryRecord) -> tuple[int, str, str]:
    return (MATCH_TYPE_ORDER.get(entry.entry_type, 999), entry.title.lower(), entry.source_id)


def _score_match(
    entry: SystemsEntryRecord,
    *,
    target_title: str,
    alias_titles: frozenset[str],
    class_name: str,
    subclass_name: str,
) -> int:
    title = normalize_lookup(entry.title)
    if title == target_title:
        score = 100
    elif title in alias_titles:
        score = 92
    else:
        return 0

    metadata = entry.metadata or {}
    for name, field in ((class_name, "class_name"), (subclass_name, "subclass_name")):
        owner = normalize_lookup(str(metadata.get(field) or ""))
        if name and owner:
            if owner != name:
                return 0
            score += 25
    return score


def _pick_best_match(
    entries: list[SystemsEntryRecord],
    *,
    target_name: str,
    class_name: str = "",
    subclass_name: str = "",
    aliases: tuple[str, ...] = (),
) -> tuple[SystemsEntryRecord | None, list[SystemsEntryRecord]]:
    target_title = normalize_lookup(target_name)
    alias_titles = frozenset(normalize_lookup(alias) for alias in aliases)
    class_title, subclass_title = normalize_lookup(class_name), normalize_lookup(subclass_name)
    ranked = [
        (_score_match(entry, target_title=target_title, alias_titles=alias_titles,
                      class_name=class_title, subclass_name=subclass_title), entry)
        for entry in entries
    ]
    ranked.sort(key=lambda row: (-row[0], _entry_sort_key(row[1])))
    if not ranked or ranked[0][0] == 0:
        return None, []
    strongest = [entry for score, entry in ranked if score == ranked[0][0]]
    return (strongest[0] if len(strongest) == 1 else None), strongest[:5]


def _serialize_match(
    entry: SystemsEntryRecord,
    *,
    strategy: str,
    query: str,
) -> dict[str, Any]:
    return {
        "status": "matched",
        "strategy": strategy,
        "query": query,
        "entry_key": entry.entry_key,
        "entry_type": entry.entry_type,
        "title": entry.title,
        "slug": entry.slug,
        "source_id": entry.source_id,
    }


def _serialize_candidates(entries: list[SystemsEntryRecord]) -> list[dict[str, str]]:
    return [
        {
            "title": entry.title,
            "entry_type": entry.entry_type,
            "source_id": entry.source_id,
            "entry_key": entry.entry_key,
        }
        for entry in entries
    ]


def _resolve_named_entry(
    systems_service: SystemsService,
    campaign_slug: str,
    *,
    target_name: str,
    entry_types: list[str],
    class_name: str = "",
    subclass_name: str = "",
    aliases: list[str] | None = None,
) -> dict[str, Any]:
    queries = tuple(dict.fromkeys(query for query in (target_name, *(aliases or [])) if query))
    found = [
        entry for entry_type in entry_types
        for entry in systems_service.list_enabled_entries_by_identity_for_campaign(
            campaign_slug, entry_type=entry_type, exact_titles=list(queries),
        )
    ]
    best, peers = _pick_best_match(
        found, target_name=target_name,
        class_name=class_name, subclass_name=subclass_name, aliases=queries[1:],
    )
    if best is not None:
        exact = normalize_lookup(best.title) == normalize_lookup(target_name)
        query = target_name if exact else next(
            alias for alias in queries[1:] if normalize_lookup(alias) == normalize_lookup(best.title)
        )
        return _serialize_match(best, strategy="exact" if exact else "alias", query=query)
    result = {
        "status": "unresolved",
        "query": target_name,
        "candidates": _serialize_candidates(peers),
    }
    if peers:
        result["reason"] = "ambiguous"
    return result


def _feature_name_aliases(name: str) -> list[str]:
    aliases: list[str] = []
    stripped = str(name or "").strip()
    for separator in (":", " - "):
        if separator not in stripped:
            continue
        prefix, suffix = (part.strip() for part in stripped.split(separator, 1))
        for alias in (suffix, prefix):
            if alias and alias not in aliases:
                aliases.append(alias)
    return aliases


def _feature_campaign_page_aliases(name: str) -> list[str]:
    cleaned = _normalize_source_header(str(name or "")).replace(BULLET_CHAR, " ").strip()
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" -")
    aliases = [cleaned] if cleaned else []
    for alias in _feature_name_aliases(cleaned):
        if alias not in aliases:
            aliases.append(alias)
    return aliases


def _campaign_page_match_score(
    *,
    page_title: str,
    page_ref: str,
    candidates: list[str],
) -> tuple[int, str]:
    page_title_normalized = normalize_lookup(page_title)
    page_ref_normalized = normalize_lookup(page_ref)
    best_score = 0
    best_query = ""
    for candidate in candidates:
        normalized_candidate = normalize_lookup(candidate)
        if not normalized_candidate:
            continue
        score = 0
        if normalized_candidate == page_title_normalized:
            score = 100
        elif normalized_candidate == page_ref_normalized:
            score = 96
        elif page_title_normalized.startswith(normalized_candidate):
            score = 82
        elif normalized_candidate.startswith(page_title_normalized):
            score = 76
        elif normalized_candidate in page_title_normalized or normalized_candidate in page_ref_normalized:
            score = 68
        if score > best_score:
            best_score = score
            best_query = candidate
    return best_score, best_query


def resolve_definition_campaign_page_links(
    repository_store: Any,
    campaign_page_store: Any,
    campaign_slug: str,
    definition: CharacterDefinition,
) -> dict[str, Any]:
    repository = repository_store.get()
    campaign = repository.get_campaign(campaign_slug)
    if campaign is None:
        return {"features": []}

    page_records = campaign_page_store.list_page_records(
        campaign_slug,
        content_dir=Path(campaign.player_content_dir),
        include_body=False,
    )
    mechanics_pages = [
        record
        for record in page_records
        if getattr(record, "page", None) is not None
        and campaign.is_page_visible(record.page)
        and str(getattr(record.page, "section", "") or "").strip() == "Mechanics"
    ]

    feature_links: list[dict[str, Any]] = []
    for feature in list(definition.features or []):
        feature_payload = dict(feature or {})
        if feature_payload.get("systems_ref") or feature_payload.get("page_ref"):
            feature_links.append(
                {
                    "name": str(feature_payload.get("name") or ""),
                    "match": {"status": "unresolved", "reason": "already-linked"},
                }
            )
            continue
        candidates = _feature_campaign_page_aliases(str(feature_payload.get("name") or ""))
        ranked: list[tuple[int, str, Any]] = []
        for record in mechanics_pages:
            page = getattr(record, "page", None)
            page_title = str(getattr(page, "title", "") or record.page_ref).strip()
            score, query = _campaign_page_match_score(
                page_title=page_title,
                page_ref=str(record.page_ref or "").strip(),
                candidates=candidates,
            )
            if score > 0:
                ranked.append((score, query, record))
        ranked.sort(
            key=lambda item: (
                -item[0],
                str(getattr(getattr(item[2], "page", None), "title", "") or getattr(item[2], "page_ref", "")).lower(),
                str(getattr(item[2], "page_ref", "")).lower(),
            )
        )
        if not ranked or ranked[0][0] < 80:
            feature_links.append(
                {
                    "name": str(feature_payload.get("name") or ""),
                    "match": {"status": "unresolved", "query": candidates[0] if candidates else ""},
                }
            )
            continue
        top_score = ranked[0][0]
        top_matches = [item for item in ranked if item[0] == top_score]
        if len(top_matches) != 1:
            feature_links.append(
                {
                    "name": str(feature_payload.get("name") or ""),
                    "match": {"status": "unresolved", "query": top_matches[0][1]},
                }
            )
            continue
        _, query, record = top_matches[0]
        page = getattr(record, "page", None)
        feature_links.append(
            {
                "name": str(feature_payload.get("name") or ""),
                "match": {
                    "status": "matched",
                    "strategy": "campaign-page",
                    "query": query,
                    "page_ref": str(record.page_ref or "").strip(),
                    "title": str(getattr(page, "title", "") or record.page_ref).strip(),
                },
            }
        )
    return {"features": feature_links}


def _infer_subclass_match(
    systems_service: SystemsService,
    campaign_slug: str,
    definition: CharacterDefinition,
    *,
    class_name: str,
) -> dict[str, Any]:
    matched = {}
    candidates = {}
    ambiguous = False
    for feature in definition.features:
        title = str(feature.get("name") or "").strip()
        if not title or title in NON_LINKABLE_FEATURE_TITLES:
            continue
        match = _resolve_named_entry(
            systems_service, campaign_slug, target_name=title,
            entry_types=["subclass"], class_name=class_name,
        )
        if match["status"] == "matched":
            key = match["source_id"], match["entry_key"]
            matched[key] = match
            candidates[key] = {name: match[name] for name in ("title", "entry_type", "source_id", "entry_key")}
        elif match.get("reason") == "ambiguous":
            ambiguous = True
            for candidate in match["candidates"]:
                candidates[(candidate["source_id"], candidate["entry_key"])] = candidate
    if len(matched) == 1 and not ambiguous:
        return next(iter(matched.values()))
    unresolved = {"status": "unresolved", "query": class_name, "candidates": list(candidates.values())[:5]}
    if ambiguous or len(matched) > 1:
        unresolved["reason"] = "ambiguous"
    return unresolved


def resolve_definition_systems_links(
    systems_service: SystemsService,
    campaign_slug: str,
    definition: CharacterDefinition,
) -> dict[str, Any]:
    classes = ensure_profile_class_rows(definition.profile)
    class_rows: list[dict[str, Any]] = []
    for row in classes:
        class_name = str(row.get("class_name") or dict(row.get("systems_ref") or {}).get("title") or "").strip()
        subclass_name = str(row.get("subclass_name") or dict(row.get("subclass_ref") or {}).get("title") or "").strip()
        if subclass_name:
            subclass_match = _resolve_named_entry(
                systems_service, campaign_slug, target_name=subclass_name, entry_types=["subclass"], class_name=class_name,
            )
        elif class_name:
            subclass_match = _infer_subclass_match(
                systems_service, campaign_slug, definition, class_name=class_name,
            )
            if subclass_match["status"] == "matched":
                subclass_name = subclass_match["title"]
        else:
            subclass_match = {"status": "unresolved", "query": "", "candidates": []}
        class_rows.append(
            {
                "row_id": str(row.get("row_id") or "").strip(),
                "class_name": class_name,
                "subclass_name": subclass_name,
                "class": _resolve_named_entry(
                    systems_service,
                    campaign_slug,
                    target_name=class_name,
                    entry_types=["class"],
                )
                if class_name
                else {"status": "unresolved", "query": "", "candidates": []},
                "subclass": subclass_match,
            }
        )
    primary_row = dict(class_rows[0] or {}) if class_rows else {}
    profile_links = {
        "class": dict(primary_row.get("class") or {"status": "unresolved", "query": "", "candidates": []}),
        "subclass": dict(primary_row.get("subclass") or {"status": "unresolved", "query": "", "candidates": []}),
        "class_rows": class_rows,
        "species": _resolve_named_entry(
            systems_service,
            campaign_slug,
            target_name=str(definition.profile.get("species") or ""),
            entry_types=["race"],
            aliases=[str(definition.profile.get("species") or "").removeprefix("Variant ").strip()],
        )
        if definition.profile.get("species")
        else {"status": "unresolved", "query": "", "candidates": []},
        "background": _resolve_named_entry(
            systems_service,
            campaign_slug,
            target_name=str(definition.profile.get("background") or ""),
            entry_types=["background"],
        )
        if definition.profile.get("background")
        else {"status": "unresolved", "query": "", "candidates": []},
    }

    class_name = str(primary_row["class_name"]) if len(class_rows) == 1 else ""
    subclass_name = str(primary_row["subclass_name"]) if len(class_rows) == 1 else ""
    feature_links: list[dict[str, Any]] = []
    for feature in list(definition.features or []):
        name = str(feature.get("name") or "").strip()
        if not name:
            continue
        category = str(feature.get("category") or "").strip()
        if category == "feat":
            match = _resolve_named_entry(
                systems_service,
                campaign_slug,
                target_name=name,
                entry_types=["feat"],
            )
        elif category == "species_trait":
            match = {"status": "unresolved", "query": name, "reason": "no-standalone-racefeature-entry"}
        else:
            if name in NON_LINKABLE_FEATURE_TITLES:
                match = {"status": "unresolved", "query": name, "reason": "generic-sheet-row"}
            elif TRACKER_LINE_PATTERN.search(name):
                match = {"status": "unresolved", "query": name, "reason": "tracker-or-action-line"}
            else:
                entry_types = ["classfeature", "subclassfeature", "optionalfeature", "subclass", "action"]
                if name == subclass_name:
                    entry_types = ["subclass"]
                match = _resolve_named_entry(
                    systems_service,
                    campaign_slug,
                    target_name=name,
                    entry_types=entry_types,
                    class_name=class_name,
                    subclass_name=subclass_name,
                    aliases=_feature_name_aliases(name),
                )
        feature_links.append(
            {
                "name": name,
                "category": category,
                "source": str(feature.get("source") or "").strip(),
                "match": match,
            }
        )

    attack_links = [
        {
            "name": str(attack.get("name") or ""),
            "category": str(attack.get("category") or ""),
            "match": _resolve_named_entry(
                systems_service,
                campaign_slug,
                target_name=str(attack.get("name") or ""),
                entry_types=["item", "action"],
                aliases=_preferred_item_aliases(str(attack.get("name") or "")),
            ),
        }
        for attack in list(definition.attacks or [])
        if str(attack.get("name") or "").strip()
    ]

    equipment_links = [
        {
            "name": str(item.get("name") or ""),
            "match": _resolve_named_entry(
                systems_service,
                campaign_slug,
                target_name=str(item.get("name") or ""),
                entry_types=["item"],
                aliases=_preferred_item_aliases(str(item.get("name") or "")),
            ),
        }
        for item in list(definition.equipment_catalog or [])
        if str(item.get("name") or "").strip()
    ]

    spell_links = [
        {
            "name": str(spell.get("name") or ""),
            "match": _resolve_named_entry(
                systems_service,
                campaign_slug,
                target_name=str(spell.get("name") or ""),
                entry_types=["spell"],
            ),
        }
        for spell in list((definition.spellcasting or {}).get("spells") or [])
        if str(spell.get("name") or "").strip()
    ]

    return {
        "profile": profile_links,
        "features": feature_links,
        "attacks": attack_links,
        "equipment": equipment_links,
        "spells": spell_links,
    }


def _summarize_match_block(entries: list[dict[str, Any]]) -> tuple[int, int]:
    matched = sum(1 for entry in entries if dict(entry.get("match") or {}).get("status") == "matched")
    unresolved = len(entries) - matched
    return matched, unresolved


def render_systems_links_report(
    definition: CharacterDefinition,
    links: dict[str, Any],
) -> str:
    profile = dict(links.get("profile") or {})
    feature_links = list(links.get("features") or [])
    attack_links = list(links.get("attacks") or [])
    equipment_links = list(links.get("equipment") or [])
    spell_links = list(links.get("spells") or [])

    feature_matched, feature_unresolved = _summarize_match_block(feature_links)
    attack_matched, attack_unresolved = _summarize_match_block(attack_links)
    equipment_matched, equipment_unresolved = _summarize_match_block(equipment_links)
    spell_matched, spell_unresolved = _summarize_match_block(spell_links)

    lines = [
        f"# {definition.name} PDF Import Pilot",
        "",
        "## Summary",
        f"- Class: {profile.get('class', {}).get('status', 'unresolved')}",
        f"- Subclass: {profile.get('subclass', {}).get('status', 'unresolved')}",
        f"- Species: {profile.get('species', {}).get('status', 'unresolved')}",
        f"- Background: {profile.get('background', {}).get('status', 'unresolved')}",
        f"- Features: {feature_matched} matched, {feature_unresolved} unresolved",
        f"- Attacks: {attack_matched} matched, {attack_unresolved} unresolved",
        f"- Equipment: {equipment_matched} matched, {equipment_unresolved} unresolved",
        f"- Spells: {spell_matched} matched, {spell_unresolved} unresolved",
        "",
        "## Profile Links",
    ]
    def describe_unresolved(match):
        reason = match.get("reason")
        summary = f"unresolved ({reason})" if reason else "unresolved"
        candidates = ", ".join(
            f"{row['title']} ({row['entry_type']}, {row['source_id']})"
            for row in list(match.get("candidates") or [])[:5]
        )
        return f"{summary}. Candidates include {candidates}." if candidates else summary

    for label in ("class", "subclass", "species", "background"):
        payload = dict(profile.get(label) or {})
        if payload.get("status") == "matched":
            lines.append(
                f"- {label.title()}: {payload.get('title')} ({payload.get('entry_type')} {payload.get('source_id')})"
            )
        else:
            lines.append(f"- {label.title()}: {describe_unresolved(payload)}")

    def _append_block(title: str, entries: list[dict[str, Any]]) -> None:
        lines.extend(["", f"## {title}"])
        if not entries:
            lines.append("- None")
            return
        for entry in entries:
            match = dict(entry.get("match") or {})
            name = str(entry.get("name") or "")
            if match.get("status") == "matched":
                lines.append(
                    f"- {name}: {match.get('title')} ({match.get('entry_type')} {match.get('source_id')})"
                )
                continue
            lines.append(f"- {name}: {describe_unresolved(match)}")

    _append_block("Feature Links", feature_links)
    _append_block("Attack Links", attack_links)
    _append_block("Equipment Links", equipment_links)
    _append_block("Spell Links", spell_links)
    return "\n".join(lines).strip() + "\n"


def _systems_ref_from_match(match: dict[str, Any]) -> dict[str, Any] | None:
    if str(match.get("status") or "") != "matched":
        return None
    slug = str(match.get("slug") or "").strip()
    if not slug:
        return None
    return {
        "entry_key": str(match.get("entry_key") or "").strip(),
        "entry_type": str(match.get("entry_type") or "").strip(),
        "title": str(match.get("title") or "").strip(),
        "slug": slug,
        "source_id": str(match.get("source_id") or "").strip(),
    }


def _page_ref_from_match(match: dict[str, Any]) -> dict[str, Any] | None:
    if str(match.get("status") or "") != "matched":
        return None
    page_ref = str(match.get("page_ref") or "").strip()
    if not page_ref:
        return None
    title = str(match.get("title") or page_ref).strip() or page_ref
    return {
        "slug": page_ref,
        "title": title,
    }


def _attach_pdf_links(
    definition: CharacterDefinition,
    systems_links: dict[str, Any],
    *,
    campaign_page_links: dict[str, Any] | None = None,
) -> CharacterDefinition:
    linked_definition = CharacterDefinition.from_dict(copy.deepcopy(definition.to_dict()))
    profile_links = dict(systems_links.get("profile") or {})
    profile = dict(linked_definition.profile or {})
    classes = ensure_profile_class_rows(profile)
    row_links = [dict(row or {}) for row in list(profile_links.get("class_rows") or []) if isinstance(row, dict)]

    class_ref = _systems_ref_from_match(dict(profile_links.get("class") or {}))
    subclass_ref = _systems_ref_from_match(dict(profile_links.get("subclass") or {}))
    species_ref = _systems_ref_from_match(dict(profile_links.get("species") or {}))
    background_ref = _systems_ref_from_match(dict(profile_links.get("background") or {}))
    if row_links and classes:
        updated_classes: list[dict[str, Any]] = []
        for index, row in enumerate(classes):
            payload = dict(row or {})
            row_id = str(payload.get("row_id") or "").strip()
            link_row = dict(row_links[index] or {}) if index < len(row_links) else {}
            if row_id and row_id in {str(candidate.get("row_id") or "").strip() for candidate in row_links}:
                link_row = next(
                    (
                        dict(candidate)
                        for candidate in row_links
                        if str(candidate.get("row_id") or "").strip() == row_id
                    ),
                    link_row,
                )
            class_row_ref = _systems_ref_from_match(dict(link_row.get("class") or {}))
            subclass_row_ref = _systems_ref_from_match(dict(link_row.get("subclass") or {}))
            if class_row_ref is not None:
                payload["systems_ref"] = class_row_ref
                payload["class_name"] = str(payload.get("class_name") or class_row_ref.get("title") or "").strip()
            if subclass_row_ref is not None:
                payload["subclass_ref"] = subclass_row_ref
                if not str(payload.get("subclass_name") or "").strip():
                    payload["subclass_name"] = subclass_row_ref.get("title", "")
            updated_classes.append(payload)
        classes = updated_classes
        profile["classes"] = classes
        if classes:
            first_class = dict(classes[0] or {})
            if first_class.get("systems_ref"):
                profile["class_ref"] = dict(first_class.get("systems_ref") or {})
            if first_class.get("subclass_ref"):
                profile["subclass_ref"] = dict(first_class.get("subclass_ref") or {})
            else:
                profile["subclass_ref"] = None
    else:
        if class_ref is not None:
            profile["class_ref"] = class_ref
        if subclass_ref is not None:
            profile["subclass_ref"] = subclass_ref
            if classes:
                first_class = dict(classes[0] or {})
                if not str(first_class.get("subclass_name") or "").strip():
                    first_class["subclass_name"] = subclass_ref.get("title", "")
                first_class["subclass_ref"] = subclass_ref
                classes[0] = first_class
        if class_ref is not None and classes:
            first_class = dict(classes[0] or {})
            first_class["systems_ref"] = class_ref
            classes[0] = first_class
    if species_ref is not None:
        profile["species_ref"] = species_ref
    if background_ref is not None:
        profile["background_ref"] = background_ref
    if classes:
        profile["classes"] = classes
    linked_definition.profile = sync_profile_class_summary(profile)

    feature_links = list(systems_links.get("features") or [])
    feature_page_links = list((campaign_page_links or {}).get("features") or [])
    linked_features: list[dict[str, Any]] = []
    for index, feature in enumerate(list(linked_definition.features or [])):
        link = dict(feature_links[index] or {}) if index < len(feature_links) else {}
        page_link = dict(feature_page_links[index] or {}) if index < len(feature_page_links) else {}
        feature_payload = dict(feature or {})
        match = dict(link.get("match") or {})
        systems_ref = _systems_ref_from_match(match)
        if systems_ref is not None:
            feature_payload["systems_ref"] = systems_ref
        elif not feature_payload.get("page_ref") and not _needs_pdf_link_review(match):
            page_ref = _page_ref_from_match(dict(page_link.get("match") or {}))
            if page_ref is not None:
                feature_payload["page_ref"] = page_ref
        linked_features.append(feature_payload)
    if len(linked_features) == len(linked_definition.features):
        linked_definition.features = linked_features

    attack_links = list(systems_links.get("attacks") or [])
    linked_attacks: list[dict[str, Any]] = []
    for index, attack in enumerate(list(linked_definition.attacks or [])):
        link = dict(attack_links[index] or {}) if index < len(attack_links) else {}
        attack_payload = dict(attack or {})
        systems_ref = _systems_ref_from_match(dict(link.get("match") or {}))
        if systems_ref is not None:
            attack_payload["systems_ref"] = systems_ref
        linked_attacks.append(attack_payload)
    linked_definition.attacks = _normalize_attack_payloads(linked_attacks)

    equipment_links = list(systems_links.get("equipment") or [])
    linked_equipment: list[dict[str, Any]] = []
    for index, item in enumerate(list(linked_definition.equipment_catalog or [])):
        link = dict(equipment_links[index] or {}) if index < len(equipment_links) else {}
        item_payload = dict(item or {})
        systems_ref = _systems_ref_from_match(dict(link.get("match") or {}))
        if systems_ref is not None:
            item_payload["systems_ref"] = systems_ref
        linked_equipment.append(item_payload)
    linked_definition.equipment_catalog = _normalize_equipment_payloads(linked_equipment)

    spellcasting = dict(linked_definition.spellcasting or {})
    spell_links = list(systems_links.get("spells") or [])
    linked_spells: list[dict[str, Any]] = []
    for spell, link in zip(list(spellcasting.get("spells") or []), spell_links):
        spell_payload = dict(spell or {})
        systems_ref = _systems_ref_from_match(dict(link.get("match") or {}))
        if systems_ref is not None:
            spell_payload["systems_ref"] = systems_ref
        linked_spells.append(spell_payload)
    if len(linked_spells) == len(list(spellcasting.get("spells") or [])):
        spellcasting["spells"] = linked_spells
    linked_definition.spellcasting = spellcasting

    return linked_definition


def _needs_pdf_link_review(match):
    return match.get("reason") == "ambiguous"


def _pdf_profile_matches(links):
    profile = links["profile"]
    return [
        profile["species"], profile["background"],
        *(row[key] for row in profile["class_rows"] for key in ("class", "subclass")),
    ]


def apply_systems_links_to_definition(
    definition: CharacterDefinition,
    systems_links: dict[str, Any],
    *,
    existing_definition: CharacterDefinition | None = None,
    campaign_page_links: dict[str, Any] | None = None,
) -> CharacterDefinition:
    return converge_imported_definition(
        _attach_pdf_links(definition, systems_links, campaign_page_links=campaign_page_links),
        existing_definition=existing_definition,
    )


def _read_pdf_sheet(pdf_path):
    if not pdf_path.exists():
        raise FileNotFoundError(f"PDF not found: {pdf_path}")
    fields = extract_pdf_annotation_fields(pdf_path)
    synthetic_markdown = build_pdf_character_markdown(fields)
    _validate_pdf_character_fields(fields, synthetic_markdown)
    return fields, synthetic_markdown


class _PdfImportSystemsService(SystemsService):
    """Keep every legacy import lookup on the same observed settings."""

    def __init__(self, parent: SystemsService, campaign_slug: str, settings_bytes: bytes):
        super().__init__(parent.store, parent.repository_store)
        settings = yaml.safe_load(settings_bytes.decode("utf-8")) or {}
        self._campaign_slug = campaign_slug
        system = normalize_system_code(settings.get("system", ""))
        if not supports_dnd5e_character_pdf_import(system):
            raise CharacterImportError(DND5E_CHARACTER_PDF_IMPORT_UNSUPPORTED_MESSAGE)
        self._policy = (
            system, default_systems_library_slug(settings.get("systems_library", "")),
            tuple(settings.get("systems_sources") or ()), None,
        )

    def _campaign_policy_inputs(self, campaign_slug: str):
        return self._policy if campaign_slug == self._campaign_slug else None


def _prepare_pdf_matches(app, campaign_slug, pdf_path, character_slug, synthetic_markdown):
    ensure_campaign_supports_pdf_character_import(app, campaign_slug)
    definition, import_metadata = parse_character_sheet_text(
        campaign_slug, synthetic_markdown, source_path=pdf_path,
        source_type="pdf_character_sheet_annotations", imported_from=pdf_path.name,
        parser_version=PDF_PARSER_VERSION, character_slug=character_slug,
    )
    connection = get_db()
    configuration, legacy_settings = read_pdf_import_configuration(campaign_slug, connection)
    systems_service: SystemsService = app.extensions["systems_service"]
    if legacy_settings is not None:
        systems_service = _PdfImportSystemsService(systems_service, campaign_slug, legacy_settings)
    systems_service.get_campaign_library(campaign_slug)
    revision = systems_service.store.get_durable_revision(connection=connection)
    basis = PdfImportSourceBasis(campaign_slug, revision, configuration)
    links = resolve_definition_systems_links(systems_service, campaign_slug, definition)
    require_current_pdf_import_sources("pdf_import", campaign_slug, basis, connection)
    all_matches = _pdf_profile_matches(links) + [
        row["match"] for key in ("features", "attacks", "equipment", "spells") for row in links[key]
    ]
    if any(_needs_pdf_link_review(match) for match in all_matches):
        warning = "Some Systems links need review. Run pdf-pilot to inspect the candidate sources."
        import_metadata.warnings.append(warning)
        import_metadata.import_status = "warning"
    campaign_page_links = resolve_definition_campaign_page_links(
        app.extensions["repository_store"], app.extensions["campaign_page_store"], campaign_slug, definition,
    )
    return definition, import_metadata, links, campaign_page_links, basis, systems_service


def _pdf_pilot_campaign_inputs(app, campaign_slug):
    """Capture the source paths from the settings used for draft matching."""
    from .committed_publication import active, config, current

    try:
        validate_character_slug(campaign_slug)
    except CharacterPathSafetyError as exc:
        raise CharacterImportError(f"Campaign not found: {campaign_slug}") from exc

    campaigns_dir = Path(app.config["CAMPAIGNS_DIR"])
    config_path = campaigns_dir / campaign_slug / "campaign.yaml"
    connection = get_db()
    if active(connection):
        if current(campaign_slug, "config", connection=connection) is None:
            raise CharacterImportError(f"Campaign not found: {campaign_slug}")
        config_witnesses = ()
    else:
        try:
            config_path = resolve_character_path(campaigns_dir, campaign_slug, "campaign.yaml")
        except CharacterPathSafetyError as exc:
            raise CharacterImportError("The campaign settings are unavailable for PDF import.") from exc
        config_witnesses = ancestor_witnesses(config_path)
        if config_witnesses[-1].target_identity is None:
            raise CharacterImportError(f"Campaign not found: {campaign_slug}")

    configuration, legacy_settings = read_pdf_import_configuration(campaign_slug, connection)
    if legacy_settings is None:
        _, settings = config(campaign_slug, connection=connection)
    else:
        settings = yaml.safe_load(legacy_settings.decode("utf-8")) or {}
    character_config = campaign_character_config_from_settings(config_path, campaign_slug, settings)
    campaign_paths = (
        campaigns_dir, config_path.parent / settings.get("player_content_dir", "content"),
        config_path.parent / settings.get("asset_dir", "assets"), character_config.characters_dir,
    )
    if character_config.source_root != Path("."):
        campaign_paths += (character_config.source_root,)
    root_witnesses = tuple(ancestor_witnesses(path) for path in campaign_paths)
    source_roots = tuple(
        candidate for group in root_witnesses for candidate in (group[-1].path, group[-1].resolved)
    )
    witnesses = (*config_witnesses, *(witness for group in root_witnesses for witness in group))
    validate_witnesses(witnesses)
    return configuration, source_roots, witnesses


def build_pdf_character_artifacts(
    campaign_slug: str,
    pdf_path: Path,
    *,
    character_slug: str | None = None,
) -> CharacterPdfArtifacts:
    from .app import create_app
    from .config import Config
    from .db import init_database
    from .migrations import MigrationError

    captured_pdf = pdf_path.resolve()
    fields, synthetic_markdown = _read_pdf_sheet(captured_pdf)
    configured_database = Path(Config.DB_PATH).absolute()
    database = configured_database.resolve()
    if not database.is_file():
        raise CharacterImportError("The PDF pilot requires an existing source database.")
    # Keep the names of the physical input and its companions even if the
    # configured database alias changes while the scratch copy is in use.
    database_paths = (*database_export_input_paths(database), *database_export_input_paths(configured_database))
    # Even a read-only SQLite connection can create shared-memory files.
    # Only the private copy is opened by SQLite, including for setup and seeding.
    try:
        with TemporaryDirectory(prefix="cpw-pdf-pilot-input-") as workspace:
            working_db = Path(workspace) / "pilot.sqlite3"
            copy_verified_sqlite_inputs(database, working_db, allow_rollback_journal=False)
            init_database(working_db)
            app = create_app(database_path=working_db)
            with app.app_context():
                configuration, campaign_roots, witnesses = _pdf_pilot_campaign_inputs(app, campaign_slug)
                definition, metadata, links, pages, basis, _ = _prepare_pdf_matches(
                    app, campaign_slug, pdf_path, character_slug, synthetic_markdown,
                )
                if basis.configuration != configuration:
                    raise StaleCampaignRefreshPlan("config")
                validate_witnesses(witnesses)
                linked_definition = apply_systems_links_to_definition(definition, links, campaign_page_links=pages)
                return CharacterPdfArtifacts(
                    fields, synthetic_markdown, linked_definition, metadata, links, configured_database,
                    (*database_paths, *campaign_roots, pdf_path.absolute(), captured_pdf),
                )
    except StaleCampaignRefreshPlan as exc:
        raise CharacterImportError("Campaign sources changed during the PDF pilot. Run it again with stable source paths.") from exc
    except (OSError, sqlite3.Error, MigrationError) as exc:
        raise CharacterImportError("Could not prepare a stable database copy for the PDF pilot.") from exc


def import_pdf_character(
    project_root: Path,
    campaign_slug: str,
    pdf_path: Path,
    *,
    character_slug: str | None = None,
) -> CharacterPdfImportResult:
    from .app import create_app
    from .db import init_database

    _, synthetic_markdown = _read_pdf_sheet(pdf_path)
    app = create_app()
    with app.app_context():
        init_database()
        definition, metadata, links, pages, basis, systems_service = _prepare_pdf_matches(
            app, campaign_slug, pdf_path, character_slug, synthetic_markdown,
        )
        if any(_needs_pdf_link_review(match) for match in _pdf_profile_matches(links)):
            raise CharacterImportError(
                "PDF import needs an unambiguous Character profile. Run pdf-pilot to review the candidate sources."
            )
        config = load_campaign_character_config(Path(app.config["CAMPAIGNS_DIR"]), campaign_slug)
        linked_definition = _attach_pdf_links(definition, links, campaign_page_links=pages)
        saved = publish_imported_character(
            app, config, linked_definition, metadata, operation_kind="pdf_import",
            pdf_source_basis=basis, systems_service=systems_service,
        )
        return CharacterPdfImportResult(saved.definition, saved.import_metadata, saved.character_dir, saved.state_created)


def run_pdf_pilot(
    project_root: Path,
    campaign_slug: str,
    pdf_path: Path,
    *,
    character_slug: str | None = None,
    output_dir: Path | None = None,
) -> CharacterPdfPilotResult:
    try:
        artifacts = build_pdf_character_artifacts(campaign_slug, pdf_path, character_slug=character_slug)
        if output_dir is None:
            slug = artifacts.definition.character_slug
            output_dir = project_root / ".local" / "character_pdf_pilots" / f"{slug[:48]}-{uuid4().hex}"

        contents = {
            "annotation_fields.yaml": render_character_yaml("annotation_fields.yaml", artifacts.field_values),
            "synthetic_sheet.md": artifacts.synthetic_markdown,
            "definition.draft.yaml": render_character_yaml("definition.draft.yaml", artifacts.definition.to_dict()),
            "systems_links.yaml": render_character_yaml("systems_links.yaml", artifacts.systems_links),
            "pilot_report.md": render_systems_links_report(artifacts.definition, artifacts.systems_links),
        }
        paths = {"database": artifacts.configured_database, "source_roots": artifacts.source_roots}
        destination = export_destination(output_dir, **paths)
        with staged_export(destination, **paths) as stage:
            expected = {name: content.replace("\n", os.linesep).encode("utf-8") for name, content in contents.items()}
            for name, payload in expected.items():
                with (stage / name).open("xb") as output:
                    output.write(payload)
            if {path.name for path in stage.iterdir()} != expected.keys() or any(
                (stage / name).is_symlink() or (stage / name).read_bytes() != payload
                for name, payload in expected.items()
            ):
                raise CharacterImportError("The staged PDF pilot bundle failed verification.")
    except (OSError, ValueError) as exc:
        raise CharacterImportError(f"Could not publish the PDF pilot bundle. {exc}") from exc

    return CharacterPdfPilotResult(
        definition=artifacts.definition,
        import_metadata=artifacts.import_metadata,
        output_dir=destination,
        fields_path=destination / "annotation_fields.yaml",
        synthetic_markdown_path=destination / "synthetic_sheet.md",
        definition_path=destination / "definition.draft.yaml",
        systems_links_path=destination / "systems_links.yaml",
        report_path=destination / "pilot_report.md",
    )
