from __future__ import annotations

from copy import deepcopy
from typing import Any

SESSION_CHARACTER_SECTION_LABELS = {
    "overview": "Overview",
    "spells": "Spells",
    "resources": "Resources",
    "features": "Features",
    "equipment": "Equipment",
    "inventory": "Inventory",
    "abilities_skills": "Abilities and Skills",
    "notes": "Notes",
    "personal": "Personal",
}

COMBAT_CHARACTER_WORKSPACE_SECTION_LABELS = {
    "actions": "Actions",
    "bonus_actions": "Bonus Actions",
    "reactions": "Reactions",
    "attacks": "Attacks",
    "spells": "Spells",
    "resources": "Resources",
    "features": "Features",
    "equipment": "Equipment",
    "inventory": "Inventory",
    "abilities_skills": "Abilities and Skills",
}


def session_character_empty_state(*, role, can_manage_session, has_accessible_characters):
    if can_manage_session:
        return (
            "No session character available",
            "No active visible characters are available to open from the Session feature right now.",
        )
    if role == "observer":
        return (
            "Character tab unavailable",
            "Observers stay on the main Session page. Only assigned players, DMs, and admins "
            "can open the Character surface.",
        )
    if role == "player":
        return (
            "No session character available",
            "This account does not currently have a session-enabled character assigned in this "
            "campaign. Assigned players can open only their own session-enabled character here.",
        )
    if has_accessible_characters:
        return (
            "No session character available",
            "No session-enabled character is available to open right now.",
        )
    return (
        "Character tab unavailable",
        "Only assigned players, DMs, and admins can open the Session character surface.",
    )


def build_dnd_session_section_navigation(
    section_counts: dict[str, int],
    *,
    equipment_state_row_count: int,
    include_spellcasting: bool = False,
    session_character_subpage_labels: dict[str, str] | None = None,
    portrait: object | None = None,
) -> list[dict[str, object]]:
    required_counts = {
        "overview",
        "spells",
        "resources",
        "features",
        "equipment",
        "inventory",
        "abilities_skills",
        "notes",
        "personal",
    }
    missing_counts = required_counts - set(section_counts)
    if missing_counts:
        raise ValueError(
            "DND session section navigation requires exact counts for: "
            + ", ".join(sorted(missing_counts))
        )
    counts = {
        key: max(0, int(section_counts[key]))
        for key in required_counts
    }
    counts["equipment"] += max(0, int(equipment_state_row_count or 0))
    counts["personal"] += int(bool(portrait))
    labels = dict(session_character_subpage_labels or {})
    slugs = ["overview"]
    if include_spellcasting:
        slugs.append("spells")
    slugs.extend(
        [
            "resources",
            "features",
            "equipment",
            "inventory",
            "abilities_skills",
            "notes",
            "personal",
        ]
    )
    return [
        {
            "slug": slug,
            "label": labels.get(slug, SESSION_CHARACTER_SECTION_LABELS[slug]),
            "count": counts[slug],
        }
        for slug in slugs
    ]


def iter_feature_entries(entries: object):
    for item in list(entries or []):
        if not isinstance(item, dict):
            continue
        yield item
        yield from iter_feature_entries(item.get("children"))


def build_session_character_sections(
    character_detail: dict[str, object],
    *,
    equipment_state_manager: dict[str, object] | None = None,
    include_spellcasting: bool = False,
    session_character_subpage_labels: dict[str, str] | None = None,
) -> list[dict[str, object]]:
    xianxia_read = (
        dict(character_detail.get("xianxia_read") or {})
        if isinstance(character_detail.get("xianxia_read"), dict)
        else None
    )
    spellcasting = dict(character_detail.get("spellcasting") or {})
    resources = [dict(item or {}) for item in list(character_detail.get("resources") or [])]
    feature_groups = [dict(group or {}) for group in list(character_detail.get("feature_groups") or [])]
    overview_stats = [dict(item or {}) for item in list(character_detail.get("overview_stats") or [])]
    overview_stat_rows = [
        list(row or []) for row in list(character_detail.get("overview_stat_rows") or [])
    ]
    defensive_rules = [dict(item or {}) for item in list(character_detail.get("defensive_rules") or [])]
    equipment_rows = [
        dict(item or {})
        for item in list((equipment_state_manager or {}).get("rows") or [])
    ]
    item_use_actions = [
        dict(item or {}) for item in list(character_detail.get("item_use_actions") or [])
    ]
    arcane_armor_available = bool(
        dict(character_detail.get("arcane_armor_state") or {}).get("available")
        if isinstance(character_detail.get("arcane_armor_state"), dict)
        else False
    )
    divine_avatar_forms_available = bool(
        dict(character_detail.get("divine_avatar_forms_state") or {}).get("available")
        if isinstance(character_detail.get("divine_avatar_forms_state"), dict)
        else False
    )
    inventory_rows = [dict(item or {}) for item in list(character_detail.get("inventory") or [])]
    skills = [dict(item or {}) for item in list(character_detail.get("skills") or [])]
    reference_sections = [
        dict(item or {}) for item in list(character_detail.get("reference_sections") or [])
    ]
    spell_count = sum(
        len(list(section.get("spells") or []))
        for section in list(spellcasting.get("row_sections") or [])
        if isinstance(section, dict)
    )
    if xianxia_read:
        xianxia_resources = dict(xianxia_read.get("resources") or {})
        xianxia_approval = dict(xianxia_read.get("approval") or {})
        xianxia_equipment = dict(xianxia_read.get("equipment") or {})
        xianxia_inventory = dict(xianxia_read.get("inventory") or {})
        xianxia_quick_reference = dict(xianxia_read.get("quick_reference") or {})
        basic_action_count = xianxia_read.get(
            "basic_action_count", len(xianxia_read.get("basic_actions") or ()),
        )
        xianxia_status_groups = [
            dict(group or {})
            for group in list(xianxia_approval.get("status_groups") or [])
            if isinstance(group, dict)
        ]
        xianxia_counts = {
            "quick": (
                len(overview_stats)
                + int(bool(xianxia_quick_reference.get("check_formula")))
                + int(bool(xianxia_quick_reference.get("difficulty_states")))
                + int(bool(xianxia_quick_reference.get("honor_interactions")))
                + int(bool(xianxia_quick_reference.get("skill_use_guardrails")))
                + len(list(xianxia_quick_reference.get("rule_text_references") or []))
                + int(bool(xianxia_quick_reference.get("actions")))
                + int(bool(xianxia_quick_reference.get("defense")))
                + int(bool(xianxia_quick_reference.get("effort_damage")))
                + len(list(xianxia_quick_reference.get("active_state_reminders") or []))
                + int(bool(xianxia_quick_reference.get("stance_break")))
            ),
            "martial_arts": len(list(xianxia_read.get("martial_arts") or [])),
            "techniques": (
                len(list(xianxia_read.get("generic_techniques") or []))
                + basic_action_count
                + sum(len(list(group.get("records") or [])) for group in xianxia_status_groups)
                + len(list(xianxia_approval.get("dao_immolating_prepared") or []))
            ),
            "resources": (
                len(list(xianxia_resources.get("durability") or []))
                + len(list(xianxia_resources.get("energies") or []))
                + len(list(xianxia_resources.get("yin_yang") or []))
                + int(bool(xianxia_resources.get("dao")))
                + int(bool(xianxia_resources.get("insight")))
            ),
            "skills": len(list(dict(xianxia_read.get("skills") or {}).get("trained") or [])),
            "equipment": (
                1
                + len(list(xianxia_equipment.get("necessary_weapons") or []))
                + len(list(xianxia_equipment.get("necessary_tools") or []))
            ),
            "inventory": len(list(xianxia_inventory.get("quantities") or [])),
            "personal": (
                int(bool(character_detail.get("portrait")))
                + int(bool(character_detail.get("physical_description_html")))
                + int(bool(character_detail.get("personal_background_html")))
            ),
            "notes": int(bool(character_detail.get("player_notes_html"))) + len(reference_sections),
        }
        return [
            {
                "slug": slug,
                "label": label,
                "count": int(xianxia_counts.get(slug) or 0),
            }
            for slug, label in dict(session_character_subpage_labels or {}).items()
        ]

    labels = dict(session_character_subpage_labels or {})
    sections = [
        {
            "slug": "overview",
            "label": labels.get("overview", SESSION_CHARACTER_SECTION_LABELS["overview"]),
            "count": (
                sum(len(row) for row in overview_stat_rows)
                if overview_stat_rows
                else len(overview_stats)
            )
            + len(defensive_rules),
        },
    ]
    if include_spellcasting:
        sections.append(
            {
                "slug": "spells",
                "label": labels.get("spells", SESSION_CHARACTER_SECTION_LABELS["spells"]),
                "count": spell_count,
            }
        )
    sections.extend(
        [
            {
                "slug": "resources",
                "label": labels.get("resources", SESSION_CHARACTER_SECTION_LABELS["resources"]),
                "count": len(resources),
            },
            {
                "slug": "features",
                "label": labels.get("features", SESSION_CHARACTER_SECTION_LABELS["features"]),
                "count": sum(
                    len(list(group.get("entries") or [])) for group in feature_groups
                ) + int(divine_avatar_forms_available),
            },
            {
                "slug": "equipment",
                "label": labels.get("equipment", SESSION_CHARACTER_SECTION_LABELS["equipment"]),
                "count": len(equipment_rows) + len(item_use_actions) + int(arcane_armor_available),
            },
            {
                "slug": "inventory",
                "label": labels.get("inventory", SESSION_CHARACTER_SECTION_LABELS["inventory"]),
                "count": len(inventory_rows),
            },
            {
                "slug": "abilities_skills",
                "label": labels.get(
                    "abilities_skills",
                    SESSION_CHARACTER_SECTION_LABELS["abilities_skills"],
                ),
                "count": len(skills),
            },
            {
                "slug": "notes",
                "label": labels.get("notes", SESSION_CHARACTER_SECTION_LABELS["notes"]),
                "count": int(bool(character_detail.get("player_notes_html")))
                + len(reference_sections),
            },
            {
                "slug": "personal",
                "label": labels.get("personal", SESSION_CHARACTER_SECTION_LABELS["personal"]),
                "count": (
                    int(bool(character_detail.get("portrait")))
                    + int(bool(character_detail.get("physical_description_html")))
                    + int(bool(character_detail.get("personal_background_html")))
                ),
            },
        ]
    )
    return sections


def _inert_historical_feature_groups(value: object) -> list[dict[str, Any]]:
    groups = deepcopy([
        dict(group) for group in list(value or []) if isinstance(group, dict)
    ])
    for group in groups:
        for feature in iter_feature_entries(group.get("entries")):
            if feature.get("suppressed_historical"):
                feature["activation_type"] = "passive"
                feature["combat_availability"] = {"available": False, "reason": "Source needs repair."}
                feature["metadata"] = ["Needs source repair"]
                feature["href"] = ""
                feature["systems_ref"] = {}
                feature.pop("tracker_ref", None)
    return groups


def _iter_combat_features(feature_groups: list[dict[str, Any]]):
    for group in feature_groups:
        group_title = str(group.get("title") or "Features").strip() or "Features"
        for feature in iter_feature_entries(group.get("entries")):
            feature_payload = dict(feature or {})
            if feature_payload.get("suppressed_historical"):
                continue
            combat_availability = dict(feature_payload.get("combat_availability") or {})
            if combat_availability and not bool(combat_availability.get("available", True)):
                continue
            activation_type = str(feature_payload.get("activation_type") or "").strip().lower()
            yield activation_type, group_title, feature_payload


def _combat_hidden_attacks(value: object, *, for_json: bool) -> list[dict[str, str]]:
    attacks = []
    for item in list(value or []):
        if isinstance(item, dict):
            name = str(item.get("name") or "").strip()
            if not name and not for_json:
                continue
            href = str(item.get("href") or "").strip()
        else:
            if for_json and not item:
                continue
            name = str(item).strip()
            href = ""
        if name:
            attacks.append({"name": name, "href": href})
    return attacks


def build_combat_character_workspace_sections(
    character_detail: dict[str, object],
    equipment_state_manager: dict[str, object],
) -> tuple[list[dict[str, object]], str]:
    action_features: list[dict[str, object]] = []
    bonus_action_features: list[dict[str, object]] = []
    reaction_features: list[dict[str, object]] = []
    features_by_activation = {
        "action": action_features, "bonus_action": bonus_action_features, "reaction": reaction_features,
    }
    feature_groups = _inert_historical_feature_groups(character_detail.get("feature_groups"))
    for activation_type, group_title, feature_payload in _iter_combat_features(feature_groups):
        if activation_type in features_by_activation:
            feature_payload.pop("children", None)
            feature_payload["group_title"] = group_title
            features_by_activation[activation_type].append(feature_payload)

    attack_reminders = [dict(item or {}) for item in list(character_detail.get("attack_reminders") or [])]
    defensive_rules = [dict(item or {}) for item in list(character_detail.get("defensive_rules") or [])]
    spellcasting = dict(character_detail.get("spellcasting") or {})
    resources = [dict(item or {}) for item in list(character_detail.get("resources") or [])]
    attacks = [dict(item or {}) for item in list(character_detail.get("attacks") or [])]
    hidden_attacks = _combat_hidden_attacks(character_detail.get("hidden_attacks"), for_json=False)
    equipment_rows = [dict(item or {}) for item in list(equipment_state_manager.get("rows") or [])]
    item_use_actions = [dict(item or {}) for item in list(character_detail.get("item_use_actions") or [])]
    arcane_armor_state = (
        dict(character_detail.get("arcane_armor_state") or {})
        if isinstance(character_detail.get("arcane_armor_state"), dict)
        else {}
    )
    divine_avatar_forms_state = (
        dict(character_detail.get("divine_avatar_forms_state") or {})
        if isinstance(character_detail.get("divine_avatar_forms_state"), dict)
        else {}
    )
    inventory_rows = [dict(item or {}) for item in list(character_detail.get("inventory") or [])]
    equipment_item_refs = {
        str(item_ref).strip()
        for item_ref in list(equipment_state_manager.get("equipment_item_refs") or [])
        if str(item_ref).strip()
    }
    attunable_item_refs = {
        str(item_ref).strip()
        for item_ref in list(equipment_state_manager.get("attunable_item_refs") or [])
        if str(item_ref).strip()
    }
    for item in inventory_rows:
        item_ref = str(item.get("item_ref") or item.get("id") or "").strip()
        item["show_equipped_badge"] = bool(item_ref in equipment_item_refs and item.get("is_equipped"))
        item["show_attuned_badge"] = bool(item_ref in attunable_item_refs and item.get("is_attuned"))
    currency_rows = [dict(item or {}) for item in list(character_detail.get("currency") or [])]
    other_currency = [str(item).strip() for item in list(character_detail.get("other_currency") or []) if str(item).strip()]
    abilities = [dict(item or {}) for item in list(character_detail.get("abilities") or [])]
    skills = [dict(item or {}) for item in list(character_detail.get("skills") or [])]
    proficiency_groups = [dict(item or {}) for item in list(character_detail.get("proficiency_groups") or [])]

    spell_count = sum(
        len(list(section.get("spells") or []))
        for section in list(spellcasting.get("row_sections") or [])
        if isinstance(section, dict)
    )
    sections = [
        {
            "slug": "actions",
            "label": COMBAT_CHARACTER_WORKSPACE_SECTION_LABELS["actions"],
            "count": len(action_features),
            "has_content": bool(action_features),
            "features": action_features,
            "empty_message": "No action-specific features are recorded on this sheet yet.",
        },
        {
            "slug": "bonus_actions",
            "label": COMBAT_CHARACTER_WORKSPACE_SECTION_LABELS["bonus_actions"],
            "count": len(bonus_action_features),
            "has_content": bool(bonus_action_features),
            "features": bonus_action_features,
            "empty_message": "No bonus-action features are recorded on this sheet yet.",
        },
        {
            "slug": "reactions",
            "label": COMBAT_CHARACTER_WORKSPACE_SECTION_LABELS["reactions"],
            "count": len(reaction_features),
            "has_content": bool(reaction_features),
            "features": reaction_features,
            "empty_message": "No reaction features are recorded on this sheet yet.",
        },
        {
            "slug": "attacks",
            "label": COMBAT_CHARACTER_WORKSPACE_SECTION_LABELS["attacks"],
            "count": len(attacks),
            "has_content": bool(attacks or hidden_attacks or attack_reminders),
            "attacks": attacks,
            "hidden_attacks": hidden_attacks,
            "attack_reminders": attack_reminders,
            "empty_message": "No attacks are currently active on this sheet.",
        },
        {
            "slug": "spells",
            "label": COMBAT_CHARACTER_WORKSPACE_SECTION_LABELS["spells"],
            "count": spell_count,
            "has_content": bool(spellcasting),
            "spellcasting": spellcasting,
            "empty_message": "No spellcasting details are recorded on this sheet.",
        },
        {
            "slug": "resources",
            "label": COMBAT_CHARACTER_WORKSPACE_SECTION_LABELS["resources"],
            "count": len(resources),
            "has_content": bool(resources),
            "resources": resources,
            "empty_message": "No tracked limited-use resources are recorded on this sheet.",
        },
        {
            "slug": "features",
            "label": COMBAT_CHARACTER_WORKSPACE_SECTION_LABELS["features"],
            "count": sum(len(list(group.get("entries") or [])) for group in feature_groups)
            + int(bool(divine_avatar_forms_state.get("available"))),
            "has_content": bool(
                feature_groups or defensive_rules or divine_avatar_forms_state.get("available")
            ),
            "feature_groups": feature_groups,
            "defensive_rules": defensive_rules,
            "divine_avatar_forms_state": divine_avatar_forms_state,
            "empty_message": "No feature details are recorded on this sheet yet.",
        },
        {
            "slug": "equipment",
            "label": COMBAT_CHARACTER_WORKSPACE_SECTION_LABELS["equipment"],
            "count": len(equipment_rows) + len(item_use_actions) + int(bool(arcane_armor_state.get("available"))),
            "has_content": bool(equipment_rows or item_use_actions or arcane_armor_state.get("available")),
            "equipment_state_manager": equipment_state_manager,
            "arcane_armor_state": arcane_armor_state,
            "item_use_actions": item_use_actions,
            "empty_message": "No equipment is listed on this sheet yet.",
        },
        {
            "slug": "inventory",
            "label": COMBAT_CHARACTER_WORKSPACE_SECTION_LABELS["inventory"],
            "count": len(inventory_rows),
            "has_content": bool(
                inventory_rows
                or any(int(item.get("amount") or 0) for item in currency_rows)
                or other_currency
            ),
            "inventory": inventory_rows,
            "currency": currency_rows,
            "other_currency": other_currency,
            "empty_message": "No inventory or currency is listed on this sheet yet.",
        },
        {
            "slug": "abilities_skills",
            "label": COMBAT_CHARACTER_WORKSPACE_SECTION_LABELS["abilities_skills"],
            "count": len(skills),
            "has_content": bool(abilities or skills or proficiency_groups),
            "abilities": abilities,
            "skills": skills,
            "proficiency_groups": proficiency_groups,
            "empty_message": "No ability or skill details are recorded on this sheet yet.",
        },
    ]
    sections = [section for section in sections if section["has_content"]]
    default_section = next((section["slug"] for section in sections), "")
    for section in sections:
        section["is_default"] = section["slug"] == default_section
    return sections, default_section


def serialize_combat_workspace_feature(feature: dict[str, Any], *, group_title: str) -> dict[str, Any]:
    return {
        "name": str(feature.get("name") or "").strip(),
        "href": str(feature.get("href") or "").strip(),
        "group_title": group_title,
        "metadata": [str(item).strip() for item in list(feature.get("metadata") or []) if str(item).strip()],
        "description_html": str(feature.get("description_html") or "").strip(),
    }


def build_combat_character_workspace_sections_payload(
    character_detail: dict[str, object],
) -> list[dict[str, Any]]:
    action_features: list[dict[str, Any]] = []
    bonus_action_features: list[dict[str, Any]] = []
    reaction_features: list[dict[str, Any]] = []
    features_by_activation = {
        "action": action_features, "bonus_action": bonus_action_features, "reaction": reaction_features,
    }
    feature_groups = _inert_historical_feature_groups(character_detail.get("feature_groups"))
    for activation_type, group_title, feature_payload in _iter_combat_features(feature_groups):
        serialized = serialize_combat_workspace_feature(feature_payload, group_title=group_title)
        if serialized["name"] and activation_type in features_by_activation:
            features_by_activation[activation_type].append(serialized)

    attacks = [
        {
            "name": str(item.get("name") or "").strip(),
            "attack_bonus": str(item.get("attack_bonus") or item.get("to_hit") or "").strip(),
            "damage": str(item.get("damage") or item.get("damage_label") or "").strip(),
            "range": str(item.get("range") or item.get("range_label") or "").strip(),
            "notes": str(item.get("notes") or item.get("description") or "").strip(),
        }
        for item in list(character_detail.get("attacks") or [])
        if isinstance(item, dict) and str(item.get("name") or "").strip()
    ]
    hidden_attacks = _combat_hidden_attacks(character_detail.get("hidden_attacks"), for_json=True)

    feature_group_summaries = [
        {
            "title": str(group.get("title") or "Features").strip() or "Features",
            "features": [
                serialize_combat_workspace_feature(
                    dict(feature or {}),
                    group_title=str(group.get("title") or "Features").strip() or "Features",
                )
                for feature in iter_feature_entries(group.get("entries"))
                if str(dict(feature or {}).get("name") or "").strip()
            ],
        }
        for group in feature_groups
    ]

    sections = [
        {
            "slug": "actions",
            "label": COMBAT_CHARACTER_WORKSPACE_SECTION_LABELS["actions"],
            "count": len(action_features),
            "features": action_features,
            "empty_message": "No action-specific features are recorded on this sheet yet.",
        },
        {
            "slug": "bonus_actions",
            "label": COMBAT_CHARACTER_WORKSPACE_SECTION_LABELS["bonus_actions"],
            "count": len(bonus_action_features),
            "features": bonus_action_features,
            "empty_message": "No bonus-action features are recorded on this sheet yet.",
        },
        {
            "slug": "reactions",
            "label": COMBAT_CHARACTER_WORKSPACE_SECTION_LABELS["reactions"],
            "count": len(reaction_features),
            "features": reaction_features,
            "empty_message": "No reaction features are recorded on this sheet yet.",
        },
        {
            "slug": "attacks",
            "label": COMBAT_CHARACTER_WORKSPACE_SECTION_LABELS["attacks"],
            "count": len(attacks),
            "attacks": attacks,
            "hidden_attacks": hidden_attacks,
            "empty_message": "No attacks are currently active on this sheet.",
        },
        {
            "slug": "features",
            "label": COMBAT_CHARACTER_WORKSPACE_SECTION_LABELS["features"],
            "count": sum(len(group["features"]) for group in feature_group_summaries),
            "feature_groups": feature_group_summaries,
            "empty_message": "No feature details are recorded on this sheet yet.",
        },
    ]
    return [
        section
        for section in sections
        if int(section.get("count") or 0) > 0 or section.get("hidden_attacks")
    ]
