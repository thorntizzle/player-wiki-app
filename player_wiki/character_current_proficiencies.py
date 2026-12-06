"""Current proficiency qualification over retained decisions and enabled sources."""
from __future__ import annotations

from .character_profile import profile_class_rows
from .character_skill_adoptions import digest

NATIVE_REPLACEMENT_TOOL_REASON = "derived_from_confirmed_native_tool_replacement"


def qualify_class_proficiency_bonus(definition, class_rows, field_statuses, verified_class_rows):
    """Bind proficiency bonus to the current verified class levels."""
    from .character_source_authority import CONFLICT, MANUAL, UNKNOWN, VERIFIED, EffectiveStatus, _text

    class_ids = [_text(row.get("row_id")) for row in class_rows]
    pb_derivation_valid = (class_ids and all(class_ids) and len(class_ids) == len(set(class_ids))
            and set(class_ids) == verified_class_rows
            and all(type(row.get("level")) is int and row["level"] > 0 for row in class_rows))
    if pb_derivation_valid:
        total_level = sum(row["level"] for row in class_rows)
        expected_pb = 2 + (total_level - 1) // 4
        if dict(definition.stats or {}).get("proficiency_bonus") == expected_pb:
            field_statuses = tuple(
                EffectiveStatus(row.path, VERIFIED, row.raw, expected_pb,
                                "derived_from_current_class_level")
                if row.path == "stats.proficiency_bonus" and row.status != CONFLICT else row
                for row in field_statuses
            )
        else:
            pb_derivation_valid = False
    if not pb_derivation_valid:
        field_statuses = tuple(
            EffectiveStatus(row.path, UNKNOWN, row.raw, None,
                            "proficiency_formula_owner_unproven")
            if row.path == "stats.proficiency_bonus" and row.status not in {MANUAL, CONFLICT} else row
            for row in field_statuses
        )
    return field_statuses


def qualify_class_and_background(definition, systems_service, field_statuses, verified_class_rows):
    """Qualify level-derived PB and exact class and background grants."""
    from .character_builder import (
        _extract_class_weapon_proficiencies,
        _extract_multiclass_gained_weapon_proficiencies,
        validated_background_instrument_names,
    )
    from .character_source_authority import (
        UNKNOWN, VERIFIED, EffectiveStatus, _current_systems_entry, _source_identity, _text,
    )

    class_rows = profile_class_rows(definition.profile)
    field_statuses = qualify_class_proficiency_bonus(definition, class_rows, field_statuses, verified_class_rows)
    native_weapon_grants: set[str] = set()
    for index, class_row in enumerate(class_rows):
        row_id = _text(class_row.get("row_id"))
        if row_id not in verified_class_rows:
            continue
        source_kind, source_key = _source_identity(class_row)
        entry = _current_systems_entry(definition.campaign_slug, source_kind, source_key, systems_service)
        if entry is None or _text(getattr(entry, "entry_type", "")) != "class":
            continue
        values = (_extract_class_weapon_proficiencies(entry) if index == 0
                  else _extract_multiclass_gained_weapon_proficiencies(entry))
        native_weapon_grants.update(_text(value).casefold() for value in values if _text(value))
    if native_weapon_grants:
        field_statuses = tuple(
            EffectiveStatus(row.path, VERIFIED, row.raw, row.raw,
                            "derived_from_current_class_weapon_grant")
            if (row.path.startswith("proficiencies.weapons.")
                and row.path.removeprefix("proficiencies.weapons.") in native_weapon_grants
                and row.status == UNKNOWN) else row
            for row in field_statuses
        )
    instrument_grants = {
        _text(name).casefold() for name in validated_background_instrument_names(
            definition, systems_service, strict=False,
        )
    } if systems_service is not None else set()
    if instrument_grants:
        field_statuses = tuple(
            EffectiveStatus(row.path, VERIFIED, row.raw, row.raw,
                            "derived_from_current_background_instrument_choice")
            if (row.path.startswith("proficiencies.tools.")
                and row.path.removeprefix("proficiencies.tools.") in instrument_grants
                and row.status == UNKNOWN) else row
            for row in field_statuses
        )
    return field_statuses


def qualify_replacement_tools(authority, definition, service, witnesses, attained=None):
    """Qualify exact retained replacement choices with an independently effective prerequisite."""
    from collections import Counter, defaultdict
    from dataclasses import replace
    from .character_armor_models import structural_selectors
    from .character_builder_equipment import _systems_ref_from_entry
    from .character_feature_proficiency_grants import contract, native_custody
    from .character_read_foundation import read_item_catalog_for_definition
    from .character_reconstruction_authority import attained_reconstruction_feature_owners
    from .character_source_authority import EffectiveStatus, UNKNOWN, VERIFIED
    from .repository import normalize_lookup

    records = definition.source.get("native_feature_proficiency_choices", [])
    if (type(records) is not list or not 1 <= len(records) <= 128
            or definition.source.get("source_type") != "native_character_builder" or service is None):
        return authority
    tool_rows = [row for row in records if type(row) is dict and type(row.get("choices")) is dict
                 and any(key.startswith(f"feature:{row.get('owner_id')}:grant_tools_")
                         for key in row["choices"] if type(key) is str)]
    if not tool_rows:
        return authority
    custody = native_custody(definition, records)
    if custody not in witnesses:
        return authority

    def tool_names(values):
        names = defaultdict(list)
        for value in values if type(values) is list else []:
            if type(value) is str:
                names[normalize_lookup(value)].append(value)
        return names

    tools = tool_names(definition.proficiencies.get("tools"))
    catalog = None
    claims = []
    for row in tool_rows:
        try:
            ref, class_row = row["systems_ref"], row["class_row_id"]
            if class_row not in authority.verified_class_rows:
                continue
            owners = [feature for feature in definition.features if feature.get("systems_ref") == ref
                      and feature.get("class_row_id") == class_row]
            if len(owners) != 1 or authority.status_for("feature", owners[0].get("id")) != VERIFIED:
                continue
            entry = service.get_entry_for_campaign(definition.campaign_slug, ref["entry_key"])
            if (entry is None or _systems_ref_from_entry(entry) != ref
                    or digest({"metadata": entry.metadata, "body": entry.body}) != row["source_digest"]):
                continue
            if not any(type(block) is dict and "ifAlreadyProficient" in block
                       for block in entry.metadata.get("tool_proficiencies", [])):
                continue
            if attained is None:
                attained = attained_reconstruction_feature_owners(definition, service,
                    armor_selectors=structural_selectors(definition, service))
            if class_row not in attained.get(entry.entry_key, ()):
                continue
            if catalog is None:
                catalog = read_item_catalog_for_definition(definition, systems_service=service,
                                                           campaign_page_records=[])
            fixed, slots = contract(entry, item_catalog=catalog)
            prior = tool_names(row["prior"].get("tools"))
            fixed_keys = {normalize_lookup(value) for value in fixed["tools"]}
            for index, slot in enumerate(slots):
                if not slot.get("condition"):
                    continue
                selected = row["choices"].get(f"feature:{row['owner_id']}:grant_tools_{index}")
                if type(selected) is not list or len(selected) != 1 or selected[0] not in slot["options"]:
                    continue
                selected_name = selected[0]
                target = normalize_lookup(selected_name)
                prerequisite = normalize_lookup(slot["condition"])
                if (target not in prior and target not in fixed_keys and len(prior[prerequisite]) == 1
                        and tools[target] == [selected_name] and len(tools[prerequisite]) == 1):
                    claims.append((selected_name, tools[prerequisite][0]))
        except (AttributeError, KeyError, TypeError, ValueError):
            continue  # A malformed or drifted owner contributes no tool claim.

    if not claims:
        return authority
    counts = Counter(tool for tool, _ in claims)
    qualified = {}
    for tool, prerequisite in claims:
        path = "proficiencies.tools." + tool.casefold()
        prior_path = "proficiencies.tools." + prerequisite.casefold()
        status = authority.field_status(path)
        prior_status = qualified.get(prior_path) or authority.field_status(prior_path)
        if (counts[tool] == 1 and status.status == UNKNOWN and status.raw == tool
                and prior_status.is_effective):
            qualified[path] = EffectiveStatus(path, VERIFIED, status.raw, tool,
                                              NATIVE_REPLACEMENT_TOOL_REASON)
    if not qualified:
        return authority
    return replace(authority, field_statuses=tuple(
        qualified.get(row.path, row) for row in authority.field_statuses))


def qualify_automatic_expertise(authority, definition, service, witnesses, attained):
    """Derive read-only expertise from a witnessed rule and qualified tools."""
    from dataclasses import replace
    from .character_feature_proficiency_grants import automatic, native_custody, require_automatic_custody
    from .character_source_authority import EffectiveStatus, VERIFIED
    from .character_source_repair import SourceRepairError
    reconstructed = isinstance(definition.source.get("native_reconstruction_choices"), dict)
    try:
        records = []
        if reconstructed:
            records.extend((row, False) for row in require_automatic_custody(definition, witnesses))
        # Creation/advancement custody joins the actual generation and prior
        # acquisition frame. Later tool grants need not recreate that history.
        acquisition_rows = definition.source.get("native_feature_proficiency_choices", [])
        recovered = any(w == native_custody(definition, acquisition_rows) for w in witnesses) if acquisition_rows else False
        if recovered:
            records.extend((row, True) for row in definition.source.get("native_feature_proficiency_choices", []))
        owners = []
        for record, native_record in records:
            ref = record["systems_ref"]
            entry = service.get_entry_for_campaign(definition.campaign_slug, ref["entry_key"])
            matches = [row for row in definition.features if row.get("systems_ref") == ref
                       and (row.get("id") == record["owner_id"] if not native_record
                            else row.get("class_row_id") == record["class_row_id"])]
            if (entry is None or not automatic(entry) or len(matches) != 1
                    or record["class_row_id"] not in authority.verified_class_rows
                    or record["class_row_id"] not in attained.get(entry.entry_key, ())
                    or authority.status_for("feature", matches[0]["id"]) != VERIFIED
                    or digest({"metadata": entry.metadata, "body": entry.body}) != record["source_digest"]):
                continue
            owners.append(record)
        if not owners:
            return authority
    except (SourceRepairError, TypeError, KeyError, ValueError):
        return authority
    statuses = {row.path: row for row in authority.field_statuses}
    observed = definition.proficiencies.get("tool_expertise")
    raw = {str(value).casefold(): value for value in observed} if type(observed) is list else {}
    tools = definition.proficiencies.get("tools")
    for tool in tools if type(tools) is list else []:
        if type(tool) is not str:
            continue
        proficiency = authority.field_status("proficiencies.tools." + tool.casefold())
        path = "proficiencies.tool_expertise." + tool.casefold()
        if proficiency.is_effective and not authority.field_status(path).is_effective:
            statuses[path] = EffectiveStatus(path, VERIFIED, raw.get(tool.casefold()), tool, "automatic_tool_expertise")
    return replace(authority, field_statuses=tuple(statuses.values()))


_CURRENT_INPUT_RECIPE = tuple((name, globals()[name]) for name in (
    "qualify_class_and_background",
    "qualify_replacement_tools",
    "qualify_automatic_expertise",
))
