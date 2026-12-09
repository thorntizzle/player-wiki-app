"""Character-owned prepared display fields for linked Combat participants."""

from dataclasses import dataclass

from flask import current_app

from .character_request_context import _checked_hp_bindings
from .committed_publication import active
from .db import get_db

from . import prepared_character_store as store
from .character_hit_dice import hit_dice_summary_from_state
from .character_store import source_writer_reserved
from .character_profile import profile_class_level_text
from .character_source_authority import SourceAuthority


ORDER_SECTION = "combat_order"
QUICK_SECTION = "combat_quick"
_VERSION = 1


@dataclass(frozen=True)
class LinkedCombatOrder:
    name: str
    subtitle: str
    dexterity_modifier: int
    committed_revision: int


@dataclass(frozen=True)
class LinkedCombatQuick:
    initiative_bonus: int
    max_hp: int
    current_hp: int
    temp_hp: int
    speed: str
    hit_dice: dict
    state_revision: int


@dataclass(frozen=True)
class LinkedCombatDisplay:
    order: LinkedCombatOrder
    quick: LinkedCombatQuick
    warnings: tuple[tuple[str, str], ...]


def has_native_rules_basis(connection, campaign_slug):
    """Admit native facts only when the observed selection has no active override."""
    return (
        connection.execute(
            "SELECT 1 FROM main.sqlite_schema WHERE type='table' AND name='campaign_rules_selections'"
        ).fetchone() is not None
        and connection.execute(
            "SELECT 1 FROM main.campaign_rules_selections WHERE campaign_slug=? AND enabled<>0",
            (campaign_slug,),
        ).fetchone() is None
    )


def build_sections(connection, record, numeric, constraints):
    """Extract only Combat facts from the existing native Character worker result."""
    definition = record.definition
    state = record.state_record
    authority = numeric.get("source_authority")
    if (definition.system != "DND-5E" or definition.status != "active"
            or type(authority) is not SourceAuthority or authority.state_revision != state.revision
            or type(record.committed_revision) is not int or record.committed_revision < 1
            or constraints is None or constraints["avatar_proof"] is not None):
        return {}
    live = store.current_live_state(connection, definition.campaign_slug, definition.character_slug, strict=True)
    if (live is None or live["revision"] != state.revision
            or store._encode(live["state"]) != store._encode(state.state)):
        return {}

    statuses = {
        "dexterity_modifier": authority.field_status("stats.ability_scores.dex.modifier"),
        "initiative_bonus": authority.field_status("stats.initiative_bonus"),
        "max_hp": authority.field_status("stats.max_hp"),
        "speed": authority.field_status("stats.speed"),
    }
    if not all(status.is_effective for status in statuses.values()):
        return {}
    values = {name: status.effective for name, status in statuses.items()}
    speed = values["speed"]
    if (any(type(values[name]) is not int for name in ("dexterity_modifier", "initiative_bonus", "max_hp"))
            or values["max_hp"] < 1 or values["max_hp"] != constraints["max_hp"]
            or type(speed) not in (str, int) or not 1 <= len(str(speed).strip()) <= 128):
        return {}

    hit_dice = hit_dice_summary_from_state(definition, state.state)
    for pool in hit_dice["pools"]:
        if not authority.resource_status("hit_die", str(pool["faces"])).is_effective:
            return {}
        pool["can_edit"] = True

    if not has_native_rules_basis(connection, definition.campaign_slug):
        return {store.COMBAT_RULES_DEFERRED: True}
    return {
        ORDER_SECTION: {
            "schema": _VERSION,
            "name": definition.name,
            "subtitle": profile_class_level_text(definition.profile, default="").strip(),
            "dexterity_modifier": values["dexterity_modifier"],
            "committed_revision": record.committed_revision,
        },
        QUICK_SECTION: {
            "schema": _VERSION,
            "initiative_bonus": values["initiative_bonus"],
            "max_hp": values["max_hp"],
            "speed": str(speed).strip(),
            "hit_dice": hit_dice,
            "warnings": list(authority.warnings),
        },
    }


def _native_basis(connection, campaign_slug):
    extensions = current_app.extensions
    return (
        get_db() is connection and connection.in_transaction
        and active(connection) and has_native_rules_basis(connection, campaign_slug)
        and _checked_hp_bindings(extensions.get("character_state_service"),
                                 extensions.get("_native_checked_hp_authority_recipe"))
    )


def _order(connection, campaign_slug, ordered_slugs):
    if not 1 <= len(ordered_slugs) <= 256 or len(set(ordered_slugs)) != len(ordered_slugs):
        return None
    order = {}
    for slug in ordered_slugs:
        facts = _read_order(connection, campaign_slug, slug)
        if facts is None:
            return None
        order[slug] = facts
    return order


def observe(connection, campaign_slug, ordered_slugs, *, selected_slug=None):
    """Read Character's Combat fields inside the caller's authorized read snapshot."""
    if (not _native_basis(connection, campaign_slug)
            or connection.execute("PRAGMA query_only").fetchone()[0] != 1
            or (selected_slug is not None and selected_slug not in ordered_slugs)):
        return None
    order = _order(connection, campaign_slug, ordered_slugs)
    if order is None:
        return None
    quick = None
    if selected_slug is not None:
        selected = _read_quick(connection, campaign_slug, selected_slug)
        if selected is None:
            return None
        quick, _warnings = selected
    return order, quick


def read_linked_display(connection, record):
    """Reuse signed, effective display values after the committed target is admitted."""
    from .campaign_combat_service import MOVEMENT_VALUE_PATTERN

    definition = record.definition
    campaign_slug, slug = definition.campaign_slug, definition.character_slug
    if (definition.system != "DND-5E" or definition.status != "active"
            or get_db() is not connection or not connection.in_transaction
            or connection.execute("PRAGMA query_only").fetchone()[0] != 1
            or not has_native_rules_basis(connection, campaign_slug)):
        return None
    order = _read_order(connection, campaign_slug, slug)
    if (order is None or order.committed_revision != record.committed_revision
            or order.name != definition.name):
        return None
    selected = _read_quick(connection, campaign_slug, slug)
    if selected is None:
        return None
    quick, warnings = selected
    if quick.state_revision != record.state_record.revision or MOVEMENT_VALUE_PATTERN.search(quick.speed) is None:
        return None
    return LinkedCombatDisplay(order, quick, warnings)


def order_for_native_advance(connection, campaign_slug, ordered_slugs):
    """Read only signed order fields within the existing reserved turn writer."""
    if not source_writer_reserved(connection) or not _native_basis(connection, campaign_slug):
        return None
    return _order(connection, campaign_slug, ordered_slugs)


def _read_order(connection, campaign_slug, character_slug):
    facts = store.read_section(connection, campaign_slug, character_slug, ORDER_SECTION)
    if (type(facts) is not dict or facts.keys() != {
            "schema", "name", "subtitle", "dexterity_modifier", "committed_revision",
            } or type(facts["schema"]) is not int or facts["schema"] != _VERSION
            or type(facts["name"]) is not str or not facts["name"]
            or type(facts["subtitle"]) is not str
            or type(facts["dexterity_modifier"]) is not int
            or type(facts["committed_revision"]) is not int or facts["committed_revision"] < 1):
        return None
    return LinkedCombatOrder(facts["name"], facts["subtitle"], facts["dexterity_modifier"], facts["committed_revision"])


def _read_quick(connection, campaign_slug, character_slug):
    """Consume selected display facts and scalar HP from canonical Character state."""
    facts = store.read_section(connection, campaign_slug, character_slug, QUICK_SECTION)
    if (type(facts) is not dict or facts.keys() != {
            "schema", "initiative_bonus", "max_hp", "speed", "hit_dice", "warnings"}
            or type(facts["schema"]) is not int or facts["schema"] != _VERSION
            or type(facts["initiative_bonus"]) is not int
            or type(facts["max_hp"]) is not int or facts["max_hp"] < 1
            or type(facts["speed"]) is not str or not 1 <= len(facts["speed"]) <= 128
            or type(facts["hit_dice"]) is not dict or type(facts["warnings"]) is not list
            or any(type(row) is not list or len(row) != 2 or any(type(value) is not str for value in row)
                   for row in facts["warnings"])):
        return None
    health = store.current_live_hp(connection, campaign_slug, character_slug)
    if health is None:
        return None
    hp, temp, state_revision = health
    if hp > facts["max_hp"]:
        return None
    return (LinkedCombatQuick(facts["initiative_bonus"], facts["max_hp"], hp, temp,
                              facts["speed"], facts["hit_dice"], state_revision),
            tuple(tuple(row) for row in facts["warnings"]))
