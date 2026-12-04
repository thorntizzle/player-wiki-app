from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
import json
import re
from typing import Any

from .auth_store import utcnow
from .character_campaign_options import (
    extend_campaign_base_rule_modification_summary,
    normalize_campaign_character_option,
)
from .repository import slugify, title_from_slug
from .systems_models import SystemsEntryRecord

CAMPAIGN_PAGE_SOURCE_ID = "Campaign"
VALID_CAMPAIGN_PROGRESSION_KINDS = {"class", "subclass"}
PROGRESSION_IDENTITY_VERSION = "cpw_character_progression_identity"


def build_campaign_page_progression_entries(record: Any) -> list[SystemsEntryRecord]:
    metadata = dict(getattr(record, "metadata", {}) or {})
    raw_progression = metadata.get("character_progression")
    if isinstance(raw_progression, dict):
        raw_items = [raw_progression]
    elif isinstance(raw_progression, list):
        raw_items = [dict(item or {}) for item in raw_progression if isinstance(item, dict)]
    else:
        return []

    page_ref = str(getattr(record, "page_ref", "") or "").strip()
    page = getattr(record, "page", None)
    if not page_ref or page is None:
        return []

    page_title = str(getattr(page, "title", "") or "").strip() or page_ref
    default_description = str(getattr(record, "body_markdown", "") or "").strip() or str(
        getattr(page, "summary", "") or ""
    ).strip()
    entries: list[SystemsEntryRecord] = []
    seen_keys: set[tuple[str, str, str, str, str, int, str]] = set()
    seen_ids: set[str] = set()
    for index, raw_item in enumerate(raw_items, start=1):
        normalized = _normalize_campaign_progression_item(
            raw_item,
            page_ref=page_ref,
            page_title=page_title,
            default_description=default_description,
        )
        if normalized is None:
            continue
        marker = _progression_marker(normalized, display_name=True)
        identifier = _progression_identifier(metadata, raw_item, index)
        if identifier is None or marker in seen_keys or identifier in seen_ids:
            continue
        seen_keys.add(marker)
        seen_ids.add(identifier)
        entry = _build_campaign_progression_entry(
            normalized,
            page_ref=page_ref,
            page_title=page_title,
            identifier=identifier,
        )
        if entry is not None:
            entries.append(entry)
    return entries


def _progression_marker(normalized, *, display_name=False):
    name = (normalized["campaign_option"].get("feature_name")
            if display_name else normalized["declared_feature_name"])
    return (
        normalized["kind"],
        normalized["class_name"].casefold(),
        normalized["class_source"],
        normalized["subclass_name"].casefold(),
        normalized["subclass_source"],
        normalized["level"],
        str(name or "").strip().casefold(),
    )


def _uses_saved_identities(metadata):
    version = metadata.get(PROGRESSION_IDENTITY_VERSION)
    return type(version) is int and version == 1


def _progression_identifier(metadata, raw_item, index):
    if _uses_saved_identities(metadata):
        value = raw_item.get("progression_id")
        if isinstance(value, str) and re.fullmatch(r"(?:[1-9][0-9]{0,8}|p-[0-9a-f]{24})", value):
            return value
        return None
    return str(index)


def stabilize_campaign_progression_ids(metadata, prior_metadata, *, page_ref):
    """Carry accepted page-local identities across a normal publication."""
    def declarations(page):
        progression = page.get("character_progression")
        rows = [progression] if isinstance(progression, dict) else progression
        return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []

    def normalize(page, raw_item):
        return _normalize_campaign_progression_item(raw_item, page_ref=page_ref,
            page_title=str(page.get("title") or title_from_slug(page_ref)).strip() or page_ref,
            default_description="")

    def canonical_declaration(raw_item):
        return json.dumps({key: value for key, value in raw_item.items() if key != "progression_id"},
                          sort_keys=True, ensure_ascii=False, allow_nan=False)

    old_owners = {}
    occupied = {}
    old_display_owners = set()
    ambiguous_markers = set()
    for index, raw_item in enumerate(declarations(prior_metadata), start=1):
        normalized = normalize(prior_metadata, raw_item)
        if normalized is None:
            continue
        marker = _progression_marker(normalized)
        identifier = _progression_identifier(prior_metadata, raw_item, index)
        if identifier is None:
            raise ValueError("A saved progression declaration has no supported identity.")
        if identifier in occupied and occupied[identifier] != marker:
            raise ValueError("A saved progression identity has multiple owners. Reconcile the source page.")
        occupied[identifier] = marker
        display_marker = _progression_marker(normalized, display_name=True)
        if marker in old_owners or display_marker in old_display_owners:
            if _uses_saved_identities(prior_metadata):
                raise ValueError("The saved page has duplicate progression declarations.")
            if marker in old_owners:
                ambiguous_markers.add(marker)
            continue
        old_display_owners.add(display_marker)
        old_owners[marker] = identifier, raw_item

    new_owners = set()
    new_display_owners = set()
    for raw_item in declarations(metadata):
        normalized = normalize(metadata, raw_item)
        if normalized is None:
            continue
        marker = _progression_marker(normalized)
        display_marker = _progression_marker(normalized, display_name=True)
        if marker in new_owners or display_marker in new_display_owners:
            raise ValueError("Progression declarations with the same feature and rules source are ambiguous.")
        if marker in old_owners:
            identifier, prior_declaration = old_owners[marker]
            if (marker in ambiguous_markers
                    and canonical_declaration(raw_item) != canonical_declaration(prior_declaration)):
                raise ValueError("A retained progression key has more than one historical declaration. Reconcile the saved page.")
        else:
            encoded = json.dumps(marker, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            identifier = "p-" + sha256(encoded).hexdigest()[:24]
        requested = raw_item.get("progression_id", identifier)
        if requested != identifier or (identifier in occupied and occupied[identifier] != marker):
            raise ValueError("A progression identity does not match its saved declaration.")
        occupied[identifier] = marker
        new_owners.add(marker)
        new_display_owners.add(display_marker)
        raw_item["progression_id"] = identifier
    metadata[PROGRESSION_IDENTITY_VERSION] = 1


def _normalize_campaign_progression_item(
    payload: dict[str, Any],
    *,
    page_ref: str,
    page_title: str,
    default_description: str,
) -> dict[str, Any] | None:
    target = dict(payload.get("target") or {}) if isinstance(payload.get("target"), dict) else {}
    kind = str(payload.get("kind") or target.get("kind") or "").strip().lower()
    if kind not in VALID_CAMPAIGN_PROGRESSION_KINDS:
        return None

    level = _coerce_positive_int(payload.get("level", target.get("level")))
    if level <= 0:
        return None

    class_name = str(
        payload.get("class_name")
        or payload.get("class")
        or target.get("class_name")
        or target.get("class")
        or ""
    ).strip()
    if not class_name:
        return None

    subclass_name = str(
        payload.get("subclass_name")
        or payload.get("subclass")
        or target.get("subclass_name")
        or target.get("subclass")
        or ""
    ).strip()
    if kind == "subclass" and not subclass_name:
        return None

    raw_option = dict(payload.get("character_option") or {}) if isinstance(payload.get("character_option"), dict) else {}
    if not raw_option:
        raw_option = {
            "kind": "feature",
            "name": payload.get("name") or payload.get("feature_name"),
            "description_markdown": payload.get("description_markdown") or payload.get("description") or default_description,
            "activation_type": payload.get("activation_type"),
        }
        for key in ("grants", "proficiencies", "stat_adjustments", "spells", "resource"):
            if key in payload:
                raw_option[key] = deepcopy(payload.get(key))
        spell_support = payload.get("spell_support", payload.get("spellSupport"))
        if spell_support is not None:
            raw_option["spell_support"] = deepcopy(spell_support)
        spell_manager = payload.get("spell_manager", payload.get("spellManager"))
        if spell_manager is not None:
            raw_option["spell_manager"] = deepcopy(spell_manager)
    elif "kind" not in raw_option:
        raw_option["kind"] = "feature"
    if "name" not in raw_option and "feature_name" in payload:
        raw_option["name"] = payload.get("feature_name")
    if "description_markdown" not in raw_option and "description" in payload:
        raw_option["description_markdown"] = payload.get("description")

    campaign_option = normalize_campaign_character_option(
        raw_option,
        page_ref=page_ref,
        title=page_title,
        summary=default_description,
        default_kind="feature",
    )
    if campaign_option is None:
        return None
    base_rule_modification_summary = extend_campaign_base_rule_modification_summary(
        campaign_option.get("base_rule_modification_summary"),
        "character_progression",
    )
    if base_rule_modification_summary is not None:
        campaign_option["base_rule_modification_summary"] = base_rule_modification_summary

    return {
        "kind": kind,
        "class_name": class_name,
        "class_source": str(payload.get("class_source") or target.get("class_source") or "").strip().upper(),
        "subclass_name": subclass_name,
        "subclass_source": str(payload.get("subclass_source") or target.get("subclass_source") or "").strip().upper(),
        "level": level,
        "declared_feature_name": raw_option.get("name"),
        "campaign_option": campaign_option,
    }


def _build_campaign_progression_entry(
    normalized: dict[str, Any],
    *,
    page_ref: str,
    page_title: str,
    identifier: str,
) -> SystemsEntryRecord | None:
    kind = str(normalized.get("kind") or "").strip().lower()
    if kind not in VALID_CAMPAIGN_PROGRESSION_KINDS:
        return None

    campaign_option = dict(normalized.get("campaign_option") or {})
    feature_name = str(campaign_option.get("feature_name") or page_title).strip() or page_title
    if not feature_name:
        return None

    entry_type = "classfeature" if kind == "class" else "subclassfeature"
    level = int(normalized.get("level") or 0)
    metadata = {
        "page_ref": page_ref,
        "campaign_option": campaign_option,
        "class_name": str(normalized.get("class_name") or "").strip(),
        "class_source": str(normalized.get("class_source") or "").strip().upper(),
        "level": level,
        "campaign_progression_kind": kind,
    }
    if campaign_option.get("spell_support") is not None:
        metadata["spell_support"] = deepcopy(campaign_option.get("spell_support"))
    if campaign_option.get("spell_manager") is not None:
        metadata["spell_manager"] = deepcopy(campaign_option.get("spell_manager"))
    if campaign_option.get("mechanic_effects") is not None:
        metadata["mechanic_effects"] = deepcopy(campaign_option.get("mechanic_effects"))
    if campaign_option.get("modeled_effects") is not None:
        metadata["modeled_effects"] = deepcopy(campaign_option.get("modeled_effects"))
    subclass_name = str(normalized.get("subclass_name") or "").strip()
    subclass_source = str(normalized.get("subclass_source") or "").strip().upper()
    if subclass_name:
        metadata["subclass_name"] = subclass_name
    if subclass_source:
        metadata["subclass_source"] = subclass_source

    now = utcnow()
    return SystemsEntryRecord(
        id=0,
        library_slug="campaign-pages",
        source_id=CAMPAIGN_PAGE_SOURCE_ID,
        entry_key=f"campaign-page|{entry_type}|{page_ref}|{level}|{identifier}",
        entry_type=entry_type,
        slug=f"campaign-page-{slugify(page_ref)}-{entry_type}-{level}-{identifier}",
        title=feature_name,
        source_page="",
        source_path=page_ref,
        search_text=" ".join(
            part
            for part in (
                feature_name,
                str(normalized.get("class_name") or "").strip(),
                str(normalized.get("subclass_name") or "").strip(),
                str(campaign_option.get("description_markdown") or "").strip(),
                page_ref,
            )
            if part
        ).casefold(),
        player_safe_default=True,
        dm_heavy=False,
        metadata=metadata,
        body={"entries": []},
        rendered_html="",
        created_at=now,
        updated_at=now,
    )


def _coerce_positive_int(value: Any) -> int:
    try:
        normalized = int(value)
    except (TypeError, ValueError):
        return 0
    return normalized if normalized > 0 else 0
