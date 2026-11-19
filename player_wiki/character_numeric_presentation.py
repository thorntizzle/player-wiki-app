"""Pure formatting of already-qualified numeric presentation facts."""
from copy import deepcopy

NATIVE_BASELINE_FIELDS = frozenset({
    "stats.armor_class", "stats.initiative_bonus", "stats.speed", "stats.passive_perception",
    "stats.passive_insight", "stats.passive_investigation",
    "stats.carrying_capacity", "stats.push_drag_lift",
})


def historical_numeric_rows(statuses, retired_tracker_ids=()):
    rows = []
    for path, status in sorted(statuses.items()):
        if path.startswith("resource:") and path.split(":", 1)[1] in retired_tracker_ids:
            continue
        if not status["needs_repair"]:
            continue
        raw = status["raw"]
        if isinstance(raw, dict):
            summary = ", ".join(f"{key} {raw[key]}" for key in
                ("score", "bonus", "proficiency_level", "current", "max", "reset_on")
                if raw.get(key) is not None) or "recorded row"
        elif raw is None:
            summary = "no recorded value"
        else:
            summary = str(raw)
        rows.append({"label": path.replace("stats.", "").replace("_", " "),
                     "raw": summary[:160], "status": status["status"]})
    return rows


def scoped_aggregate_downgrades(before, after):
    if type(before) is not dict or type(after) is not dict or before.keys() != after.keys():
        raise ValueError("numeric status identities changed")
    changed = set()
    for key, old in before.items():
        new = after[key]
        if old.get("needs_repair") == new.get("needs_repair"):
            continue
        if not (key in NATIVE_BASELINE_FIELDS
                and set(old) == set(new) == {"status", "raw", "effective", "needs_repair"}
                and old["raw"] == new["raw"] and old["status"] == "VERIFIED"
                and old["needs_repair"] is False and type(old["effective"]) in (int, str)
                and new["status"] == "NEEDS REPAIR" and new["needs_repair"] is True
                and new["effective"] is None):
            raise ValueError("unsupported scoped aggregate warning transition")
        changed.add(key)
    return changed


def scoped_avatar_history(before, after, history):
    """Reformat certified aggregate downgrades, preserving retired omissions."""
    changed = scoped_aggregate_downgrades(before, after)
    if not changed:
        return deepcopy(history)
    if type(history) is not list:
        raise ValueError("invalid baseline warning history")
    omitted = []; index = 0
    for path, status in sorted(before.items()):
        row = historical_numeric_rows({path: status})
        if not row:
            continue
        if index < len(history) and history[index] == row[0]:
            index += 1
        elif path.startswith("resource:"):
            omitted.append(path.split(":", 1)[1])
        else:
            raise ValueError("baseline warning history is not native")
    if index != len(history):
        raise ValueError("unmatched baseline warning history")
    result = historical_numeric_rows(after, omitted)
    added = historical_numeric_rows({key: after[key] for key in changed})
    remainder = deepcopy(result)
    for row in added:
        if remainder.count(row) != 1:
            raise ValueError("ambiguous aggregate warning")
        remainder.remove(row)
    if remainder != history:
        raise ValueError("unrelated warning history changed")
    return result
