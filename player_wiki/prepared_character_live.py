"""Pure, request-local counter overlays on signed prepared presentation data.

The caller proves the same baseline epoch and reads state/revision/observation
in one snapshot. This module neither issues source authority nor writes state.
Unsupported representations decline the prepared path instead of showing an
old counter or inferring a new qualified benefit.
"""
from __future__ import annotations

import math

from .character_spell_slots import _valid_grant, spell_slot_totals
from .divine_avatar_forms import (
    divine_avatar_activation_kind, present_qualified_divine_avatar_forms_state,
    recorded_divine_avatar_form_state,
    DIVINE_AVATAR_MECHANIC_KEY, DIVINE_AVATAR_MECHANIC_VERSION,
    AVATAR_OF_MOURNING_FORM_KEY, AVATAR_OF_MOURNING_FORM_VERSION,
    DIVINE_AVATAR_FORMS_STATE_KEY, DIVINE_AVATAR_ACTION_SUCCESS_MESSAGES,
)


class LiveOverlayUnavailable(RuntimeError):
    """A fixed public decline code, without character or source evidence."""

    code = "live_overlay_unavailable"

    def __init__(self):
        super().__init__(self.code)


def _require(condition):
    if not condition:
        raise LiveOverlayUnavailable()


def _plain(value):
    remaining = 100_000
    active = set()

    def visit(item, depth=0):
        nonlocal remaining
        remaining -= 1
        _require(remaining >= 0 and depth <= 64)
        kind = type(item)
        if item is None or kind in (str, bool, int):
            return item
        if kind is float:
            _require(math.isfinite(item))
            return item
        _require(kind in (dict, list, tuple) and id(item) not in active)
        active.add(id(item))
        try:
            if kind is dict:
                _require(all(type(key) is str for key in item))
                return {key: visit(child, depth + 1) for key, child in item.items()}
            return [visit(child, depth + 1) for child in item]
        finally:
            active.remove(id(item))

    return visit(value)


def _same(left, right):
    if type(left) is not type(right):
        return False
    if type(left) is dict:
        return left.keys() == right.keys() and all(_same(left[key], right[key]) for key in left)
    if type(left) is list:
        return len(left) == len(right) and all(_same(a, b) for a, b in zip(left, right))
    return left == right


def _integer(value, minimum=0, maximum=None):
    _require(type(value) is int and value >= minimum
             and (maximum is None or value <= maximum))
    return value


def _lane(row):
    value = row.get("slot_lane_id", "")
    _require(type(value) is str)
    return value.strip()


def _slot_state(state):
    """Index actual counter rows; retain exact identity and reject ambiguity."""
    _require(type(state) is dict)
    base = state.get("spell_slots", [])
    grants = state.get("spell_slot_grants", [])
    _require(type(base) is list and type(grants) is list)
    rows = {}
    for row in base:
        _require(type(row) is dict)
        level = _integer(row.get("level"), 1, 9)
        _integer(row.get("used"), maximum=_integer(row.get("max")))
        key = (_lane(row), level)
        _require(key not in rows)
        rows[key] = row
    pools = {}
    for pool in grants:
        _require(_valid_grant(pool) and pool["id"] not in pools)
        pools[pool["id"]] = pool
    return rows, pools


def _counter(rows, pools, lane, level, *, granted=False):
    if granted:
        _require(lane in pools)
        matches = [row for row in pools[lane]["slots"] if row["level"] == level]
        _require(len(matches) == 1)
        return matches[0]
    row = rows.get((lane, level))
    if row is None and lane:
        row = rows.get(("", level))
    return row


def _usage_copy(baseline, current):
    """Raw rows are unchanged except approved usage leaves in this epoch."""
    _require(type(baseline) is dict and type(current) is dict)
    old = _plain(baseline)
    new = _plain(current)
    if "slots" in old:
        _require(type(old["slots"]) is list and type(new.get("slots")) is list
                 and len(old["slots"]) == len(new["slots"]))
        for before, after in zip(old["slots"], new["slots"]):
            _require(type(before) is dict and type(after) is dict and "used" in before)
            before["used"] = after.get("used")
    else:
        _require("used" in old)
        old["used"] = new.get("used")
    _require(_same(old, new))
    return new


def _numeric_usage(presentation, rows, pools):
    statuses = presentation.get("numeric_statuses")
    _require(type(statuses) is dict)
    for path, status in statuses.items():
        if not path.startswith("spell_slot:"):
            continue
        _require(type(status) is dict and type(status.get("needs_repair")) is bool)
        identity, separator, raw_level = path[len("spell_slot:"):].rpartition(":")
        _require(separator and len(raw_level) == 1 and raw_level.isascii() and raw_level.isdecimal())
        level = _integer(int(raw_level), 1, 9)
        granted = identity in pools
        current = _counter(rows, pools, identity, level, granted=granted)
        if current is None:
            # A missing base row has ordinary zero usage, but cannot inherit a
            # previously observed row or its numeric qualification.
            _require(status.get("raw") is None and status.get("effective") is None)
            continue
        raw = status.get("raw")
        if raw is not None:
            status["raw"] = _usage_copy(raw, pools[identity] if granted else current)
        effective = status.get("effective")
        if effective is not None:
            _require(type(effective) is dict and not status["needs_repair"])
            _integer(current["used"], maximum=_integer(effective.get("max")))
            effective["used"] = current["used"]


def _death_summary(state):
    vitals = state.get("vitals")
    _require(type(vitals) is dict)
    _integer(vitals.get("current_hp"))
    _integer(vitals.get("temp_hp"))
    saves = vitals.get("death_saves", {})
    _require(type(saves) is dict)
    successes = _integer(saves.get("successes", 0), maximum=3)
    failures = _integer(saves.get("failures", 0), maximum=3)
    if not (successes or failures):
        return None
    return (f"{successes} success{'' if successes == 1 else 'es'}, "
            f"{failures} failure{'' if failures == 1 else 's'}")


def _provenance(presentation):
    identity = presentation.pop("source_authority_identity", None)
    if identity is not None:
        _require(type(identity) is str)
        presentation["baseline_source_authority_identity"] = identity
    fields = presentation.get("projection_fields")
    if fields is not None:
        _require(type(fields) is list and all(type(field) is str for field in fields))
        presentation["projection_fields"] = [
            "baseline_source_authority_identity" if field == "source_authority_identity" else field
            for field in fields]


def _common(presentation, state, revision, rows, pools):
    vitals = state["vitals"]
    _require(type(presentation) is dict)
    presentation.update(current_hp=vitals["current_hp"], temp_hp=vitals["temp_hp"],
                        state_revision=revision)
    _numeric_usage(presentation, rows, pools)
    _provenance(presentation)


def _closed(value, keys):
    _require(type(value) is dict and set(value) <= keys)


_COST_INTS = {"rounds", "exhaustion_gained", "exhaustion_level_before",
              "exhaustion_level_after", "exhaustion_applied", "radiant_damage_applied"}
_COST_TEXT = {"kind", "status", "form_key", "reason", "resolution_id", "radiant_damage_dice"}


def _avatar_cost(cost):
    _closed(cost, _COST_INTS | _COST_TEXT)
    for key, value in cost.items():
        if key in _COST_INTS:
            _integer(value, maximum=10 if key in {"rounds", "exhaustion_gained"}
                     else None if key == "radiant_damage_applied" else 6)
        else:
            _require(type(value) is str)
    if "kind" in cost:
        _require(cost["kind"] == "avatar_form_end_cost")
    if "status" in cost:
        _require(cost["status"] in {"pending", "resolved"})
    if "form_key" in cost:
        _require(cost["form_key"] == AVATAR_OF_MOURNING_FORM_KEY)


def _avatar_transition(row):
    _closed(row, {"sequence", "action", "form_key", "resolution_id", "end_cost",
                  "before", "after", "radiant_damage_applied", "combat_revision",
                  "combat_turn_token", "counted"})
    _integer(row.get("sequence"), minimum=1)
    _require(type(row.get("action")) is str
             and row["action"] in DIVINE_AVATAR_ACTION_SUCCESS_MESSAGES
             and row.get("form_key") == AVATAR_OF_MOURNING_FORM_KEY)
    for key, value in row.items():
        if key in {"end_cost", "before", "after"}:
            _avatar_cost(value)
        elif key in {"radiant_damage_applied", "combat_revision"}:
            if key != "combat_revision" or value is not None:
                _integer(value)
        elif key in {"resolution_id", "combat_turn_token"}:
            _require(type(value) is str)
        elif key == "counted":
            _require(type(value) is bool)


def _avatar_root(root, *, nested=False):
    _closed(root, {"schema_version", "active_form", "forms", "transition_sequence",
                   "action_history", "pending_resolution", "last_resolution",
                   "last_transition", "undo_snapshot", "normalization_errors", "invalid_containers"})
    _require(type(root.get("schema_version")) is int and root["schema_version"] == 1)
    _require(type(root.get("active_form", "")) is str
             and root.get("active_form", "") in {"", AVATAR_OF_MOURNING_FORM_KEY})
    for key, expected in (("normalization_errors", []), ("invalid_containers", {})):
        if key in root:
            _require(_same(root[key], expected))
    forms = root.get("forms", {})
    _closed(forms, {AVATAR_OF_MOURNING_FORM_KEY})
    for payload in forms.values():
        _closed(payload, {"schema_version", "form_version", "rounds_elapsed",
                          "activation_sequence", "end_sequence", "last_combat_revision",
                          "cooldown_active", "mourning_wave_used", "strength_of_remembrance_used",
                          "last_end_cost", "processed_turn_ids", "last_counted_combat_turn",
                          "normalization_errors", "invalid_containers"})
        for key in ("schema_version", "form_version"):
            _require(type(payload.get(key)) is int and payload[key] == 1)
        for key, expected in (("normalization_errors", []), ("invalid_containers", {})):
            if key in payload:
                _require(_same(payload[key], expected))
        if "last_counted_combat_turn" in payload:
            _require(type(payload["last_counted_combat_turn"]) is str)
        for key in ("rounds_elapsed", "activation_sequence", "end_sequence", "last_combat_revision"):
            if key in payload:
                _integer(payload[key], maximum=10 if key == "rounds_elapsed" else None)
        for key in ("cooldown_active", "mourning_wave_used", "strength_of_remembrance_used"):
            if key in payload:
                _require(type(payload[key]) is bool)
        if "last_end_cost" in payload:
            _avatar_cost(payload["last_end_cost"])
        if "processed_turn_ids" in payload:
            tokens = payload["processed_turn_ids"]
            _require(type(tokens) is list and len(tokens) <= 10
                     and all(type(token) is str and bool(token) for token in tokens)
                     and len(set(tokens)) == len(tokens))
    if "transition_sequence" in root:
        _integer(root["transition_sequence"])
    if "action_history" in root:
        history = root["action_history"]
        _require(type(history) is list and len(history) <= 20)
        for row in history:
            _avatar_transition(row)
    if "last_transition" in root:
        _avatar_transition(root["last_transition"])
    for key in ("pending_resolution", "last_resolution"):
        if key in root:
            _avatar_cost(root[key])
    if "undo_snapshot" in root:
        _require(not nested)
        snapshot = root["undo_snapshot"]
        _closed(snapshot, {"action", "form_key", "forms_state", "exhaustion_present",
                           "exhaustion_level", "resolution_id", "exhaustion_level_after"})
        _require(snapshot.get("action") == "end"
                 and snapshot.get("form_key") == AVATAR_OF_MOURNING_FORM_KEY
                 and type(snapshot.get("exhaustion_present")) is bool)
        _integer(snapshot.get("exhaustion_level"), maximum=6)
        if "exhaustion_level_after" in snapshot:
            _integer(snapshot["exhaustion_level_after"], maximum=6)
        if "resolution_id" in snapshot:
            _require(type(snapshot["resolution_id"]) is str)
        _avatar_root(snapshot.get("forms_state"), nested=True)


_VARIANT_SCOPES = {"quick", "features", "spellcasting", "session_overview", "resources", "notes"}
_NUMERIC_ROOTS = {"abilities", "skills", "overview_stats", "overview_stat_rows",
                  "attacks", "hidden_attacks", "attack_reminders", "spellcasting",
                  "numeric_statuses", "prepared_spell_manager"}


def _variant_patches(target, patches, *, header=False):
    _require(type(target) is dict and type(patches) is list and len(patches) <= 20_000)
    seen = set()
    for patch in patches:
        _require(type(patch) is dict and set(patch) == {"path", "value"})
        path = patch["path"]
        _require(type(path) is list and 1 <= len(path) <= 32
                 and all(type(key) in (str, int) for key in path)
                 and type(path[0]) is str
                 and path[0] in ({"numeric_statuses"} if header else _NUMERIC_ROOTS))
        identity = tuple(path)
        _require(identity not in seen)
        seen.add(identity)
        if path[0] == "numeric_statuses":
            _require(len(path) >= 3 and path[2] != "raw")
        if path[0] == "prepared_spell_manager":
            _require(len(path) >= 4 and path[1] == "sections" and type(path[2]) is int
                     and (len(path) == 4 and path[3] == "can_add_spell"
                          or len(path) == 6 and path[3] == "counts"
                          and type(path[4]) is int and path[5] == "value"))
        parent = target
        for key in path[:-1]:
            _require((type(parent) is dict and type(key) is str and key in parent)
                     or (type(parent) is list and type(key) is int and 0 <= key < len(parent)))
            parent = parent[key]
        leaf = path[-1]
        _require((type(parent) is dict and type(leaf) is str and leaf in parent)
                 or (type(parent) is list and type(leaf) is int and 0 <= leaf < len(parent)))
        _require(type(parent[leaf]) not in (dict, list)
                 and type(patch["value"]) not in (dict, list))
        parent[leaf] = _plain(patch["value"])


def recognized_avatar_counter_kind(state):
    """Recognize the existing closed lifecycle without issuing any authority.

    Read overlays and separately worker-proved counter writes share this raw
    representation check. No normalization can turn unknown state into absence.
    """
    _require(type(state) is dict)
    features = state.get("feature_states", {})
    _require(type(features) is dict)
    if "exhaustion_level" in state:
        _integer(state["exhaustion_level"], maximum=6)
    if DIVINE_AVATAR_FORMS_STATE_KEY in features:
        _avatar_root(features[DIVINE_AVATAR_FORMS_STATE_KEY])
    kind = divine_avatar_activation_kind(state)
    _require(kind in {"inactive", "active"})
    return kind


def _avatar_context(dto, state, capability):
    """Choose a qualified numeric variant and freshly format native lifecycle."""
    _require(type(dto) is dict)
    features = state.get("feature_states", {})
    _require(type(features) is dict)
    raw_present = DIVINE_AVATAR_FORMS_STATE_KEY in features
    if capability is None:
        _require(dto.get("available") is False and not raw_present
                 and "exhaustion_level" not in state)
        return None, _plain(dto)
    _require(type(capability) is dict and set(capability) == {
        "schema_version", "mechanic_key", "mechanic_version", "form_key",
        "form_version", "max_hp", "variants"})
    for key, expected in (("schema_version", 1),
            ("mechanic_key", DIVINE_AVATAR_MECHANIC_KEY),
            ("mechanic_version", DIVINE_AVATAR_MECHANIC_VERSION),
            ("form_key", AVATAR_OF_MOURNING_FORM_KEY),
            ("form_version", AVATAR_OF_MOURNING_FORM_VERSION)):
        _require(type(capability.get(key)) is type(expected) and capability[key] == expected)
    maximum = _integer(capability["max_hp"], minimum=1)
    _require(dto.get("available") is True and dto.get("display_only") is False
             and dto.get("state_errors") == [])
    kind = recognized_avatar_counter_kind(state)
    variants = capability["variants"]
    _require(type(variants) is dict and set(variants) == {"inactive", "active"})
    for variant in variants.values():
        _require(type(variant) is dict and set(variant) == {"sections", "header"}
                 and type(variant["sections"]) is dict
                 and type(variant["header"]) is list
                 and all(type(patches) is list for patches in variant["sections"].values()))
        sections = variant["sections"]
        scopes = set(sections)
        # Older signed heads duplicated exactly the same patches for Play.
        _require(scopes == _VARIANT_SCOPES or (
            scopes == _VARIANT_SCOPES | {"session_spells"}
            and _same(sections["session_spells"], sections["spellcasting"])))
    presented = present_qualified_divine_avatar_forms_state(
        state, form_keys=[capability["form_key"]], max_hp=maximum,
        cleanup_available=recorded_divine_avatar_form_state(
            state, capability["form_key"], allow_active_end_conditions=True))
    _require(presented.get("state_errors") == [])
    return variants[kind], _plain(presented)


def overlay_metadata(metadata, state, revision, live_observation):
    """Return detached prepared HTML metadata with current local counters.

    Private fields are request-local inputs for overlay_section, never signed
    preparation output, template context fields, or authority for a mutation.
    """
    result, live = _plain(metadata), _plain(state)
    _require(type(result) is dict and type(live) is dict)
    _integer(revision)
    baseline_revision = _integer(result.get("state_revision"))
    _require(revision >= baseline_revision and "private_live_state" not in result
             and "private_baseline_state_revision" not in result)
    shell = result.get("shell")
    _require(type(shell) is dict)
    summary = _death_summary(live)
    previous_avatar = shell.get("divine_avatar_forms_state")
    variant, current_avatar = _avatar_context(
        previous_avatar, live, result.get("avatar_numeric_variants"))
    shell["divine_avatar_forms_state"] = current_avatar
    rows, pools = _slot_state(live)
    header, roster = result.get("header"), result.get("roster")
    _require(type(header) is dict and type(roster) is dict
             and type(header.get("state_revision")) is int
             and header["state_revision"] == baseline_revision)
    if variant is not None:
        _variant_patches(header, variant["header"], header=True)
        old_exhaustion = _integer(previous_avatar.get("exhaustion_level"), maximum=6)
        new_exhaustion = _integer(live.get("exhaustion_level", 0), maximum=6)
        counts = result.get("section_counts")
        _require(type(counts) is dict)
        counts["overview"] = (_integer(counts.get("overview"))
                              + int(bool(new_exhaustion)) - int(bool(old_exhaustion)))
    _common(header, live, revision, rows, pools)
    if "death_save_summary" in header:
        header["death_save_summary"] = summary
    roster.update(current_hp=live["vitals"]["current_hp"], temp_hp=live["vitals"]["temp_hp"],
                  state_revision=revision)
    from .prepared_character_resources import overlay as overlay_resources
    try:
        model = result.get("resource_live_model")
        overlay_resources(model, live, roster)
        if model["plan"]:
            _integer(live["vitals"]["current_hp"], maximum=_integer(header.get("max_hp")))
    except (TypeError, ValueError, KeyError, IndexError):
        raise LiveOverlayUnavailable() from None
    _provenance(roster)
    if "death_save_summary" in roster:
        roster["death_save_summary"] = summary
    shell["death_save_summary"] = summary
    result.update(state_revision=revision, private_baseline_state_revision=baseline_revision,
                  private_live_state=live, _live_observation=_plain(live_observation),
                  private_avatar_numeric_variant=variant)
    return result


def _overview(presentation, state):
    for field, nested in (("overview_stats", False), ("overview_stat_rows", True)):
        if field not in presentation:
            continue
        values = presentation[field]
        _require(type(values) is list)
        labels = []
        for row in (values if nested else [values]):
            _require(type(row) is list)
            for stat in row:
                _require(type(stat) is dict)
                label = stat.get("label")
                if label == "Current HP":
                    value = stat.get("value")
                    _require(type(value) is str and " / " in value)
                    # Retain the qualified max, raw/repair label and suffix.
                    stat["value"] = f"{presentation['current_hp']} / {value.split(' / ', 1)[1]}"
                    labels.append(label)
                elif label == "Temp HP":
                    stat["value"] = str(presentation["temp_hp"])
                    labels.append(label)
        _require(sorted(labels) == ["Current HP", "Temp HP"])
    # Native DND overview has three fixed rows followed by an optional fourth
    # row: Exhaustion, Carrying Capacity, Push / Drag / Lift, in that order.
    # Exhaustion is live and may create/remove the fourth row entirely.
    if "overview_stat_rows" in presentation:
        rows = presentation["overview_stat_rows"]
        _require(3 <= len(rows) <= 4 and "overview_stats" in presentation)
        flattened = [stat for row in rows for stat in row]
        _require(_same(flattened, presentation["overview_stats"]))
        fourth = rows[3] if len(rows) == 4 else []
        _require(all(stat.get("label") in {"Exhaustion", "Carrying Capacity", "Push / Drag / Lift"}
                     for stat in fourth))
        fourth = [stat for stat in fourth if stat.get("label") != "Exhaustion"]
        exhaustion = _integer(state.get("exhaustion_level", 0), maximum=6)
        if exhaustion:
            fourth.insert(0, {"label": "Exhaustion",
                              "value": f"{exhaustion}{' (fatal)' if exhaustion >= 6 else ''}"})
        presentation["overview_stat_rows"] = [*rows[:3], *([fourth] if fourth else [])]
        presentation["overview_stats"] = [
            _plain(stat) for row in presentation["overview_stat_rows"] for stat in row]


def _spellcasting(spellcasting, rows, pools):
    if spellcasting is None:
        return
    _require(type(spellcasting) is dict and type(spellcasting.get("slot_pools")) is list)
    contributions = spellcasting["slot_pools"]
    _require(all(type(pool) is dict for pool in contributions))
    original_alias = contributions[0].get("slots") if len(contributions) == 1 else []
    _require(_same(spellcasting.get("slots"), original_alias))
    lookup = {}
    for pool in contributions:
        _require(type(pool) is dict and type(pool.get("id")) is str
                 and type(pool.get("slots")) is list
                 and type(pool.get("needs_repair")) is bool)
        for slot in pool["slots"]:
            _require(type(slot) is dict and type(slot.get("can_edit")) is bool
                     and type(slot.get("is_granted")) is bool)
            lane, level = _lane(slot), _integer(slot.get("level"), 1, 9)
            _require(lane == pool["id"] and (lane, level) not in lookup)
            current = _counter(rows, pools, lane, level, granted=slot["is_granted"])
            used = current["used"] if current is not None else 0
            _integer(used)
            if slot["can_edit"]:
                maximum = _integer(slot.get("max"))
                _integer(used, maximum=maximum)
                slot["available"] = maximum - used
            else:
                _require(slot.get("max") is None and slot.get("available") is None)
            slot["used"] = used
            lookup[(lane, level)] = slot
    spellcasting["slots"] = _plain(contributions[0]["slots"]) if len(contributions) == 1 else []
    spellcasting["slot_totals"] = spell_slot_totals(contributions)
    flexible = spellcasting.get("flexible_casting")
    if flexible is None:
        return
    _require(type(flexible) is dict and type(flexible.get("enabled")) is bool
             and type(flexible.get("convert_options")) is list)
    enabled = flexible["enabled"]
    if enabled:
        current = _integer(flexible.get("current"))
        maximum = _integer(flexible.get("maximum"))
        _require(current <= maximum)
    for option in flexible["convert_options"]:
        _require(type(option) is dict)
        key = (_lane(option), _integer(option.get("level"), 1, 9))
        _require(key in lookup and lookup[key]["can_edit"])
        slot = lookup[key]
        for field in ("used", "available"):
            option[field] = slot[field]
        option["enabled"] = bool(enabled and slot["available"] > 0
                                 and current + key[1] <= maximum)


def overlay_section(selected, metadata, *, include_live_notes=True):
    """Detach a baseline section and overlay its usage-dependent fields only."""
    result = _plain(selected)
    _require(type(result) is dict and type(metadata) is dict
             and type(result.get("state_revision")) is int
             and type(metadata.get("private_baseline_state_revision")) is int
             and result.get("state_revision") == metadata.get("private_baseline_state_revision"))
    state = metadata.get("private_live_state")
    _require(type(state) is dict)
    revision = _integer(metadata.get("state_revision"))
    summary = _death_summary(state)
    rows, pools = _slot_state(state)
    variant = metadata.get("private_avatar_numeric_variant")
    if result.get("presentation_scope") == "inventory":
        # This optional pane retains its dedicated native numeric qualification.
        # Its closed envelope admits ordinary usage, but declines a different
        # Avatar numeric selector rather than borrowing another pane's patches.
        kind = metadata.get("private_inventory_avatar_kind")
        _require((kind is None) == (variant is None))
        if kind is not None:
            _require(kind == recognized_avatar_counter_kind(state))
    elif result.get("presentation_scope") == "equipment":
        equipment_variants = metadata.get("private_equipment_avatar_variants")
        if variant is None:
            _require(equipment_variants is None)
        else:
            _require(type(equipment_variants) is dict
                     and set(equipment_variants) == {"inactive", "active"})
            kind = recognized_avatar_counter_kind(state)
            _variant_patches(result, equipment_variants[kind])
    elif variant is not None:
        _require(type(result.get("presentation_scope")) is str)
        scope = {"overview": "session_overview", "spells": "spellcasting"}.get(
            result.get("presentation_scope"), result.get("presentation_scope"))
        _require(type(variant) is dict and scope in _VARIANT_SCOPES)
        previous_numeric = _plain(result.get("numeric_statuses")) if scope in {"resources", "notes"} else None
        _variant_patches(result, variant["sections"][scope])
        if scope in {"resources", "notes"}:
            from .character_numeric_presentation import scoped_avatar_history
            try:
                result["historical_numeric_rows"] = scoped_avatar_history(previous_numeric,
                    result.get("numeric_statuses"), result.get("historical_numeric_rows"))
            except (TypeError, ValueError, KeyError):
                raise LiveOverlayUnavailable() from None
    _common(result, state, revision, rows, pools)
    result["death_save_summary"] = summary
    result["divine_avatar_forms_state"] = _plain(metadata["shell"]["divine_avatar_forms_state"])
    _overview(result, state)
    if "spellcasting" in result:
        _spellcasting(result["spellcasting"], rows, pools)
    from .prepared_character_resources import overlay as overlay_resources
    scope = {"overview": "session_overview", "spells": "spellcasting"}.get(
        result.get("presentation_scope"), result.get("presentation_scope"))
    try:
        overlay_resources(metadata.get("resource_live_model"), state, result, section=scope)
    except (TypeError, ValueError, KeyError, IndexError):
        raise LiveOverlayUnavailable() from None
    if scope == "notes" and include_live_notes:
        notes = metadata.get("private_live_notes")
        model = metadata.get("notes_live_model")
        _require(type(notes) is dict and set(notes) == {"player_notes_markdown", "player_notes_html"}
                 and all(type(value) is str for value in notes.values()))
        _require(type(model) is dict and type(model.get("reference_count")) is int
                 and model["reference_count"] >= 0 and type(result.get("reference_sections")) is list
                 and len(result["reference_sections"]) == model["reference_count"])
        result.update(notes)
    return result
