"""Player-facing descriptions of already-qualified sheet review facts."""

from .character_profile import ensure_profile_class_rows

_VALUE_LABELS = {
    "armor class": "Armor Class",
    "max hp": "Maximum HP",
    "carrying capacity": "Carrying capacity",
    "push drag lift": "Push, drag, or lift limit",
    "spellcasting.spell save dc": "Spell save DC",
    "spellcasting.spell attack bonus": "Spell attack bonus",
}

_SOURCE_LABELS = {
    "external_proficiency_unconfirmed": "Acquired proficiencies",
    "source_needs_repair": "Linked Character sources",
    "replacement_source_needs_repair": "Replacement features",
    "source_collision": "Source effects",
    "source_row_collision": "Spell sources",
    "numeric_authority_unknown": "Character totals",
}

_EQUIPMENT_REVIEW_CODES = frozenset({
    "activation_migration_required", "conflicting_id_and_catalog_ref",
    "missing_state_id", "duplicate_state_id", "orphan_or_duplicate_definition_id",
    "malformed_inventory_row", "partial_activation_row", "missing_or_duplicate_definition_id",
    "missing_state_row", "new_definition_row",
})


def present_level_up_sources(profile, setup):
    def describe(name, ref, options, selection):
        ref = ref if isinstance(ref, dict) else {}
        saved_name = str(name or ref.get("title") or "").strip()
        saved_source = str(ref.get("source_id") or "").strip()
        selected = any(option["value"] == selection for option in options)
        matches = [
            option for option in options
            if option["title"].casefold() == saved_name.casefold()
            and (not saved_source or option["source_id"].casefold() == saved_source.casefold())
        ]
        return {
            "saved_name": saved_name,
            "saved_source": saved_source,
            "available_match": matches[0] if not selected and len(matches) == 1 else None,
            "unavailable": bool(selection) and not selected,
        }

    fields = {}
    for row, saved in zip(setup["class_rows"], ensure_profile_class_rows(profile)):
        fields[row["class_field_name"]] = describe(
            row["class_name"], saved.get("systems_ref"), row["class_options"], row["class_selected"],
        )
        fields[row["subclass_field_name"]] = describe(
            row["subclass_name"], saved.get("subclass_ref"), row["subclass_options"], row["subclass_selected"],
        )
    for kind in ("species", "background"):
        name = f"repair_{kind}_slug"
        fields[name] = describe(profile.get(kind), profile.get(f"{kind}_ref"),
                                setup[f"{kind}_options"], setup["values"].get(name))
    return fields


def _saved_value_label(label, resource_names, item_names):
    family, _, identity = label.partition(":")
    if family == "hit die" and identity.isdecimal():
        return f"d{identity} Hit Dice"
    if family == "spell slot":
        level = identity.rsplit(":", 1)[-1]
        return f"Level {level} spell slots" if level.isdecimal() else "Spell slots"
    if family == "resource":
        return resource_names.get(identity, "Resource uses")
    if family == "item charge":
        return f"{item_names[identity]} uses" if identity in item_names else "Item uses"
    return _VALUE_LABELS.get(label, label.replace(".", " ").capitalize())


def present_character_review(character, page, *, show_vitals=False):
    history = character.get("historical_numeric_rows") or []
    warnings = character.get("projection_warnings") or []
    if not history and not warnings:
        return None

    resources = character.get("resources") or []
    items = character.get("inventory") or []
    resource_names = {row["id"].replace("_", " "): row["label"] for row in resources}
    item_names = {row["id"].replace("_", " "): row["name"] for row in items}
    values = [_saved_value_label(row["label"], resource_names, item_names) for row in history]
    equipment_review = any(row.get("code") in _EQUIPMENT_REVIEW_CODES for row in warnings)
    values.extend(
        "Equipment selections" if row.get("code") in _EQUIPMENT_REVIEW_CODES
        else _SOURCE_LABELS.get(row.get("code"), "Character calculations")
        for row in warnings
    )

    blocked = []
    if show_vitals or page in {"quick", "overview"}:
        if character.get("hp_edit_allowed") is False:
            blocked.append("current HP")
        blocked.extend(f"{pool['label']} Hit Dice" for pool in (character.get("hit_dice") or {}).get("pools", [])
                       if pool.get("can_edit") is False)
    if page in {"quick", "resources"}:
        blocked.extend(row["label"] for row in resources if row.get("can_edit") is False)
    if page in {"spellcasting", "spells"}:
        for pool in (character.get("spellcasting") or {}).get("slot_pools", []):
            blocked.extend(f"{slot['label']} spell slots" for slot in pool.get("slots", [])
                           if slot.get("can_edit") is False)
    if page == "inventory":
        for item in items:
            uses = item.get("item_uses_rule")
            if uses and not uses["known"] and not uses.get("can_admit"):
                blocked.append(f"{item['name']} uses")

    return {
        "affected_values": tuple(dict.fromkeys(values)),
        "blocked": tuple(dict.fromkeys(blocked)),
        "show_before_content": bool(blocked or page in {"quick", "overview", "issues"}
                                    or (page == "equipment" and equipment_review)),
        "equipment_review": equipment_review,
        "history": history,
        "warnings": warnings,
    }
