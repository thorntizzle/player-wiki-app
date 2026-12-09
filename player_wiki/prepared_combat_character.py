"""Signed Character display inputs consumed inside an authorized Combat read."""

from hashlib import sha256

from . import prepared_character_store as store
from .character_combat_facts import has_native_rules_basis
from .character_mechanics_projection import project_item_action_slot_usage, stock_item_action_slot_usage
from .character_spell_slots import spell_slot_options_from_contributions
from .prepared_character_live import LiveOverlayUnavailable, overlay_section


EQUIPMENT_FIELDS = ("arcane_armor_state", "item_use_actions")
WORKSPACE_FIELDS = {
    "quick": ("overview_stats", "defensive_rules", "attacks", "hidden_attacks",
              "attack_reminders", "abilities", "skills", "proficiency_groups",
              "projection_warnings", "historical_numeric_rows"),
    "features": ("feature_groups", "divine_avatar_forms_state"),
    "spellcasting": ("spellcasting",),
    "resources": ("resources",),
    "inventory": ("inventory", "currency", "other_currency"),
}


def _slot_basis(rows):
    if type(rows) is not list:
        return rows
    return [
        {**row, "used": 0} if (type(row) is dict and type(row.get("used")) is int
                               and type(row.get("max")) is int and 0 <= row["used"] <= row["max"])
        else row
        for row in rows
    ]


def equipment_state_digest(state, *, hp_independent=False, live_slots=False):
    # The worker opts in only after qualifying the stock, non-Avatar Combat
    # inputs. Only qualified usage leaves are replaced; slot and grant shape
    # and all other action inputs remain in the signed basis.
    if hp_independent:
        vitals = state.get("vitals")
        if type(vitals) is dict:
            state = {**state, "vitals": {
                key: (0 if key in {"current_hp", "temp_hp"} and type(value) is int and value >= 0 else value)
                for key, value in vitals.items()
            }}
    if live_slots:
        state = dict(state)
        if "spell_slots" in state:
            state["spell_slots"] = _slot_basis(state["spell_slots"])
        if type(state.get("spell_slot_grants")) is list:
            state["spell_slot_grants"] = [
                {**pool, "slots": _slot_basis(pool["slots"])}
                if type(pool) is dict and "slots" in pool else pool
                for pool in state["spell_slot_grants"]
            ]
    return sha256(store._encode(state).encode("utf-8")).hexdigest()


def _actions_with_current_slots(actions, spellcasting):
    if not stock_item_action_slot_usage():
        raise LiveOverlayUnavailable()
    if not actions:
        return []
    if not isinstance(spellcasting, dict):
        raise LiveOverlayUnavailable()
    options = spell_slot_options_from_contributions(spellcasting["slot_pools"])
    refreshed = []
    for action in actions:
        if action["kind"] != "spell_slot_item_attack":
            raise LiveOverlayUnavailable()
        update = project_item_action_slot_usage(action, options)
        if _action_slot_shape(action) != _action_slot_shape(update):
            raise LiveOverlayUnavailable()
        refreshed.append(update)
    return refreshed


def _action_slot_shape(action):
    return [{key: value for key, value in row.items() if key not in {"used", "available"}}
            for row in action["slot_options"]]


def supports_equipment_slot_refresh(actions, raw_actions, spellcasting):
    # The full presenter can suppress disqualified slot options or apply a
    # repair reason. Retain exact state for that contract instead of reviving it.
    if actions != raw_actions:
        return False
    try:
        return _actions_with_current_slots(actions, spellcasting) == actions
    except (LiveOverlayUnavailable, KeyError, TypeError, ValueError):
        return False


def read_workspace(db, campaign, record):
    """Compose only the fields rendered by Combat from the caller's snapshot."""
    from .prepared_character_inventory import UnsupportedInventory, overlay as overlay_inventory
    from .prepared_character_reader import _metadata

    definition = record.definition
    slug = definition.character_slug
    if (definition.campaign_slug != campaign.slug or definition.system != "DND-5E"
            or definition.status != "active"
            or not db.in_transaction or db.execute("PRAGMA query_only").fetchone()[0] != 1
            or not has_native_rules_basis(db, campaign.slug)
            or not stock_item_action_slot_usage()):
        return None
    equipment = store.read_section(db, campaign.slug, slug, store.COMBAT_EQUIPMENT_SECTION)
    if (type(equipment) is not dict
            or equipment.keys() != {"state_digest", "hp_independent", "live_slots", "detail", "manager"}
            or type(equipment["hp_independent"]) is not bool
            or type(equipment["live_slots"]) is not bool
            or type(equipment["detail"]) is not dict or set(equipment["detail"]) != set(EQUIPMENT_FIELDS)
            or type(equipment["manager"]) is not dict
            or equipment["state_digest"] != equipment_state_digest(
                record.state_record.state, hp_independent=equipment["hp_independent"],
                live_slots=equipment["live_slots"])):
        return None
    try:
        metadata, _token = _metadata(db, campaign.slug, slug, campaign_context=campaign,
                                      include_notes=False, required=False, consume=False)
        if (metadata is None or metadata["name"] != definition.name
                or metadata["committed_revision"] != record.committed_revision
                or metadata["state_revision"] != record.state_record.revision
                or equipment_state_digest(metadata["private_live_state"],
                    hp_independent=equipment["hp_independent"],
                    live_slots=equipment["live_slots"]) != equipment["state_digest"]):
            return None
        detail = {"slug": slug, "state_revision": record.state_record.revision, **equipment["detail"]}
        for section, fields in WORKSPACE_FIELDS.items():
            payload = store.read_section(db, campaign.slug, slug, section)
            if type(payload) is not dict:
                return None
            baseline = payload["presentation"] if section == "inventory" else payload
            if (baseline["slug"] != slug or baseline["name"] != definition.name
                    or baseline["state_revision"] != metadata["private_baseline_state_revision"]):
                return None
            if section == "inventory":
                selected = overlay_inventory(payload, metadata)
            else:
                selected = overlay_section(payload, metadata, include_live_notes=False)
            detail.update({field: selected[field] for field in fields})
        if equipment["live_slots"]:
            detail["item_use_actions"] = _actions_with_current_slots(
                detail["item_use_actions"], detail["spellcasting"])
        return detail, equipment["manager"]
    except (LiveOverlayUnavailable, UnsupportedInventory, KeyError, TypeError, RecursionError):
        return None
