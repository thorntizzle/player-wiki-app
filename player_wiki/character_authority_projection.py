"""Read-only sheet projection from independently qualified Character facts."""
from __future__ import annotations

from typing import Any

from .character_models import CharacterDefinition


def suppress_unknown_numbers(authority, definition: CharacterDefinition, *,
                             item_catalog: dict[str, Any] | None = None,
                             _avatar_display_candidate: bool = False) -> CharacterDefinition:
    """Return a read-only effective sheet with disputed arithmetic withheld.

    This runs after the legacy normalizer has built its internal formula
    candidate. Its candidate numbers are never exposed as effective when
    an input owner is unknown. Historical values remain on the raw record
    and in this snapshot's status.raw for manager/table reference.
    """
    # Preserve the callback owner checked by the native qualification recipes.
    from .character_source_authority import CONFLICT, NEEDS_REPAIR, UNKNOWN, _text, deepcopy

    payload = deepcopy(definition.to_dict())
    stats = dict(payload.get("stats") or {})
    abilities = dict(stats.get("ability_scores") or {})
    for key, label in (("str", "strength"), ("dex", "dexterity"),
                       ("con", "constitution"), ("int", "intelligence"),
                       ("wis", "wisdom"), ("cha", "charisma")):
        for alias in (key, label):
            if alias not in abilities:
                continue
            row = dict(abilities.get(alias) or {})
            for metric in ("score", "modifier", "save_bonus"):
                status = authority.field_status(f"stats.ability_scores.{key}.{metric}")
                if (_avatar_display_candidate and status.is_effective
                        and status.reason in {"baseline_authorized", "derived_from_authorized_score",
                                              "derived_from_authorized_inputs"}):
                    # Explicit arithmetic candidate for a qualified Avatar
                    # display, never a replacement numeric authority.
                    continue
                if status.reason == "baseline_authorized" and status.is_effective:
                    row[metric] = deepcopy(status.effective)
                    continue
                if not status.is_effective:
                    row[metric] = None
                elif status.reason != "baseline_authorized":
                    row[metric] = deepcopy(status.effective)
            abilities[alias] = row
    stats["ability_scores"] = abilities
    for key in ("proficiency_bonus", "max_hp", "armor_class", "initiative_bonus",
                "speed", "passive_perception", "passive_insight",
                "passive_investigation", "carrying_capacity", "push_drag_lift"):
        status = authority.field_status(f"stats.{key}")
        if not status.is_effective:
            stats[key] = None
        elif (status.reason != "baseline_authorized" and not (
                _avatar_display_candidate
                and status.reason == "derived_from_qualified_native_recipe")):
            stats[key] = deepcopy(status.effective)
    # Rebuild formatted reminder strings after input qualification; the
    # historical strings may already contain an unqualified numeric DC.
    from .character_builder_equipment import _derive_attack_reminder_state_from_character_inputs
    reminder_definition = authority.effective_definition(definition)
    reminder_scores = {key: (dict(abilities.get(key) or {}).get("score")
                            if _avatar_display_candidate else
                            authority.field_status(f"stats.ability_scores.{key}.score").effective)
                       for key in ("str", "dex", "con", "int", "wis", "cha")
                       if authority.field_status(f"stats.ability_scores.{key}.score").is_effective}
    stats["attack_reminder_state"] = _derive_attack_reminder_state_from_character_inputs(
        features=reminder_definition.features,
        equipment_catalog=reminder_definition.equipment_catalog, item_catalog=item_catalog,
        ability_scores=reminder_scores,
        proficiency_bonus=authority.field_status("stats.proficiency_bonus").effective,
        source_authority=authority,
    )
    payload["stats"] = stats
    for row in list(payload.get("skills") or []):
        if not isinstance(row, dict):
            continue
        name = _text(row.get("name")).casefold()
        ability = {
            "athletics": "str", "acrobatics": "dex", "sleight of hand": "dex",
            "stealth": "dex", "arcana": "int", "history": "int",
            "investigation": "int", "nature": "int", "religion": "int",
            "animal handling": "wis", "insight": "wis", "medicine": "wis",
            "perception": "wis", "survival": "wis", "deception": "cha",
            "intimidation": "cha", "performance": "cha", "persuasion": "cha",
        }.get(name)
        if ability and not authority.field_status(f"stats.ability_scores.{ability}.score").is_effective:
            row["bonus"] = None
        if authority.field_status(f"skills.{name}").status in {UNKNOWN, CONFLICT}:
            row["authority_status"] = NEEDS_REPAIR
            row["bonus"] = None
    proficiencies = dict(payload.get("proficiencies") or {})
    for kind, entries in proficiencies.items():
        proficiencies[kind] = [entry for entry in list(entries or [])
                               if authority.field_status(
                                   f"proficiencies.{kind}.{_text(entry).casefold()}"
                               ).is_effective]
    automatic_tools = [row.effective for row in authority.field_statuses
                       if row.reason == "automatic_tool_expertise" and row.is_effective]
    if automatic_tools:
        proficiencies["tool_expertise"] = list(dict.fromkeys(
            list(proficiencies.get("tool_expertise") or []) + automatic_tools))
    payload["proficiencies"] = proficiencies
    for attack in list(payload.get("attacks") or []):
        if isinstance(attack, dict) and not authority.attack_inputs_effective(attack, definition):
            attack["authority_status"] = NEEDS_REPAIR
            attack["mechanics_suppressed"] = True
            for key in ("attack_bonus", "attack_roll_bonus", "to_hit_bonus",
                        "damage_bonus", "save_dc", "damage_formula", "damage"):
                if key in attack:
                    attack[key] = None
    spellcasting = dict(payload.get("spellcasting") or {})
    manual_records = list(spellcasting.get("manual_authorizations") or [])
    class_rows = list(spellcasting.get("class_rows") or [])
    # A summary has no independent row identity. Qualify owned rows first,
    # then derive the single-class summary from that exact qualified row.
    for row in [*([] if class_rows else [spellcasting]), *class_rows,
                *list(spellcasting.get("source_rows") or [])]:
        if not isinstance(row, dict):
            continue
        for metric in ("spell_attack_bonus", "spell_save_dc"):
            if metric in row:
                row_id = _text(row.get("source_row_id") or row.get("class_row_id"))
                independently_manual = bool(row_id and any(
                    authority.manual_authorization(
                        record, character_slug=definition.character_slug,
                        target_kind="source_row", target_id=row_id, metric=metric,
                        definition=definition,
                    ) for record in manual_records
                ))
                ability_name = _text(row.get("spellcasting_ability")).casefold()
                ability_key = {"strength": "str", "dexterity": "dex",
                               "constitution": "con", "intelligence": "int",
                               "wisdom": "wis", "charisma": "cha"}.get(ability_name)
                raw_provenance = row.get("spell_metric_provenance")
                metric_record = raw_provenance.get(metric) if isinstance(raw_provenance, dict) else None
                is_formula = isinstance(metric_record, dict) and metric_record.get("kind") == "formula"
                family = "source" if row.get("source_row_id") else "class"
                formula_safe = bool(
                    authority.formula_metric_verified(family, row_id, metric) and ability_key
                    and is_formula
                    and authority.field_status("stats.proficiency_bonus").is_effective
                    and authority.field_status(f"stats.ability_scores.{ability_key}.score").is_effective
                )
                if is_formula and not independently_manual and not formula_safe:
                    row[metric] = None
    if class_rows:
        for metric in ("spell_attack_bonus", "spell_save_dc"):
            spellcasting[metric] = class_rows[0].get(metric) if len(class_rows) == 1 else None
    for template in list(payload.get("resource_templates") or []):
        if not isinstance(template, dict):
            continue
        status = authority.resource_status("resource", _text(template.get("id")))
        if not status.is_effective:
            template["authority_status"] = NEEDS_REPAIR
            for key in ("max", "initial_current", "reset_on", "reset_to"):
                template[key] = None
        elif (status.reason == "derived_from_current_managed_owner"
              and isinstance(status.effective, dict)):
            template["initial_current"] = status.effective["initial_current"]
    if authority.native_grant_view is not None:
        spellcasting = authority._native_spell_projection(definition, spellcasting)
    payload["spellcasting"] = spellcasting
    return CharacterDefinition.from_dict(payload)

_CURRENT_INPUT_RECIPE = (("suppress_unknown_numbers", suppress_unknown_numbers),)
