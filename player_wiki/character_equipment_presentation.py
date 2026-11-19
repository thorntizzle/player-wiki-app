"""Shared plain display reducers; source resolution and permissions stay native."""
from __future__ import annotations


def activation_display(inventory_item, *, requires_attunement,
                       supports_weapon_wield_mode, resolved_weapon_wield_mode,
                       weapon_wield_mode_label):
    equipped = (bool(resolved_weapon_wield_mode) if supports_weapon_wield_mode
                else bool(inventory_item.get("is_equipped", False)))
    if supports_weapon_wield_mode and equipped:
        label = weapon_wield_mode_label(resolved_weapon_wield_mode)
    else:
        label = "Equipped" if equipped else "Not equipped"
    return {
        "is_equipped": equipped,
        "equipped_label": label,
        "is_attuned": bool(inventory_item.get("is_attuned", False)) if requires_attunement else False,
        "weapon_wield_mode": resolved_weapon_wield_mode,
    }


def manager_counts(rows, maximum):
    attuned = sum(1 for row in rows if bool(row.get("is_attuned")))
    return {
        "attuned_count": attuned,
        "equipped_count": sum(1 for row in rows if bool(row.get("is_equipped"))),
        "max_attuned_items": maximum,
        "at_attunement_limit": attuned >= maximum if maximum > 0 else True,
        "over_attunement_limit": attuned > maximum,
    }
