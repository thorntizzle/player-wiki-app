from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, replace
from functools import wraps
from inspect import signature
from types import SimpleNamespace
from typing import Any, Callable

# Retain the real partial app bootstrap once; never import or adopt a later app.
import sys as _inventory_sys
from types import ModuleType as _InventoryModuleType, FunctionType as _InventoryFunctionType
from ._native_read_policy import _function_recipe_matches as _inventory_recipe_matches
_INVENTORY_SYS_MODULES = _inventory_sys.modules
_INVENTORY_APP = _INVENTORY_SYS_MODULES.get("player_wiki.app")
_INVENTORY_PACKAGE = _INVENTORY_SYS_MODULES.get("player_wiki")
_INVENTORY_APP_NAMESPACE = (vars(_INVENTORY_APP)
    if type(_INVENTORY_APP) is _InventoryModuleType else None)
_INVENTORY_PACKAGE_NAMESPACE = (vars(_INVENTORY_PACKAGE)
    if type(_INVENTORY_PACKAGE) is _InventoryModuleType else None)

from .divine_avatar_forms import (
    DIVINE_AVATAR_CURRENT_SOURCE_ACTIONS,
    divine_avatar_forms_state_from,
    end_divine_avatar_form_automatically,
    transition_divine_avatar_form,
)
from .character_adjustments import effective_recoverable_max_hp
from .character_currency import CurrencyDelta, DND_CURRENCY_KEYS, parse_currency_intent
from .character_hit_dice import (
    apply_long_rest_hit_dice_recovery,
    derive_hit_dice_max_pools,
    hit_dice_rest_changes,
    hit_dice_summary_from_state,
    normalize_hit_dice_state_payload,
    recover_verified_hit_dice_pools,
    set_hit_dice_current_values,
    set_verified_hit_dice_current_values,
)
from .character_models import CharacterRecord, CharacterStateRecord
from .character_profile import profile_class_rows
from .character_service import validate_state
from .character_spell_slots import normalize_spell_slot_lane_id, spell_slot_lane_title_map
from .character_store import (
    CharacterStateConflictError, CharacterStateStore, source_write_transaction,
    source_writer_reserved,
)
from .repository import slugify
from .rich_text import sanitize_rich_markdown
from .system_policy import is_dnd_5e_system, is_xianxia_system
from .xianxia_character_model import (
    XIANXIA_CURRENCY_KEYS,
    XIANXIA_ENERGY_KEYS,
    xianxia_energy_max,
    xianxia_hp_max,
    xianxia_stance_max,
    xianxia_yang_max,
    xianxia_yin_max,
    normalize_xianxia_inventory_row,
    normalize_xianxia_dying_rounds,
)


_XIANXIA_ENERGY_LABELS = {
    "jing": "Jing",
    "qi": "Qi",
    "shen": "Shen",
}


@dataclass(slots=True)
class CharacterRestChange:
    label: str
    from_value: str
    to_value: str


@dataclass(slots=True)
class CharacterRestPreview:
    rest_type: str
    label: str
    changes: list[CharacterRestChange]
    adjustments: dict[str, Any]
    skipped: list[str]
    can_apply: bool


class CharacterStateService:
    def __init__(self, state_store: CharacterStateStore,
                 authority_provider: Callable[[CharacterRecord], Any] | None = None) -> None:
        self.state_store = state_store
        self.authority_provider = authority_provider
        self.item_action_resolver: Callable[[CharacterRecord, str], dict[str, Any]] | None = None
        self.divine_avatar_validator_factory: Callable[
            [CharacterRecord, str], Callable[[dict[str, Any]], None] | None
        ] | None = None

    def current_authority(self, record: CharacterRecord) -> Any | None:
        if not is_dnd_5e_system(record.definition.system):
            return None
        from .committed_publication import active
        if not active(self.state_store_connection()):
            return None
        if self.authority_provider is None:
            raise ValueError("Character numeric authority is unavailable.")
        authority = self.authority_provider(record)
        if (authority is None or authority.state_revision != record.state_record.revision
                or not getattr(authority, "identity", "")):
            raise ValueError("Character numeric authority changed. Refresh before saving.")
        return authority

    def _require_field(self, record: CharacterRecord, path: str) -> Any | None:
        authority = self.current_authority(record)
        if authority is not None and not authority.field_status(path).is_effective:
            raise ValueError("This Character value needs manager repair before it can change.")
        return authority

    def _require_resource(self, record: CharacterRecord, kind: str, stable_id: str) -> Any | None:
        authority = self.current_authority(record)
        if authority is not None and not authority.resource_status(kind, stable_id).is_effective:
            raise ValueError("This Character pool needs manager repair before it can change.")
        return authority

    def normalize_legacy_state(
        self, record: CharacterRecord, *, expected_revision: int, apply: bool = False,
    ) -> dict[str, Any]:
        """Operator-only, revision-bound normalization of known missing defaults.

        Full native validation is appropriate here once, before preparation;
        ordinary counter writes must not perform unrelated schema repair.
        """
        from flask import current_app, has_app_context, has_request_context
        from .committed_publication import active
        from .character_state_normalization import normalize_current_inventory_defaults

        if (not has_app_context() or has_request_context() or not active()
                or type(self) is not CharacterStateService
                or type(apply) is not bool
                or not is_dnd_5e_system(record.definition.system)
                or record.definition.status != "active"
                or not current_app.config.get("PREPARED_CHARACTER_EXPLICIT_READS")
                or record.definition.campaign_slug not in current_app.config.get("PREPARED_CHARACTER_CAMPAIGNS", ())
                or record.definition.character_slug not in current_app.config.get("PREPARED_CHARACTER_SLUGS", ())):
            raise ValueError("Explicit normalization is unavailable for this target.")
        if type(expected_revision) is not int or expected_revision < 1 or expected_revision != record.state_record.revision:
            raise CharacterStateConflictError("Character state changed before normalization.")
        return normalize_current_inventory_defaults(self, record,
            expected_revision=expected_revision, apply=apply)

    def update_vitals(
        self,
        record: CharacterRecord,
        *,
        expected_revision: int,
        current_hp: Any | None = None,
        temp_hp: Any | None = None,
        current_stance: Any | None = None,
        temp_stance: Any | None = None,
        current_jing: Any | None = None,
        current_qi: Any | None = None,
        current_shen: Any | None = None,
        current_yin: Any | None = None,
        current_yang: Any | None = None,
        current_dao: Any | None = None,
        hit_dice_current: dict[int, Any] | None = None,
        hp_delta: Any | None = None,
        temp_hp_delta: Any | None = None,
        clear_temp_hp: bool = False,
        updated_by_user_id: int | None = None,
        commit: bool = True,
        refresh_live_views: bool = False,
    ) -> CharacterStateRecord:
        xianxia = is_xianxia_system(record.definition.system)
        values = (current_hp, temp_hp, hp_delta, temp_hp_delta)
        if xianxia:
            values += (current_stance, temp_stance, current_jing, current_qi,
                       current_shen, current_yin, current_yang, current_dao)
        elif hit_dice_current:
            values += tuple(hit_dice_current.values())
        if not clear_temp_hp and not any(value is not None and str(value).strip() for value in values):
            raise ValueError("Supply a Vitals field to edit.")

        from .prepared_character_writes import try_write_vitals
        prepared = try_write_vitals(
            self, record, expected_revision=expected_revision,
            updated_by_user_id=updated_by_user_id, commit=commit,
            current_hp=current_hp, temp_hp=temp_hp, hp_delta=hp_delta,
            temp_hp_delta=temp_hp_delta, clear_temp_hp=clear_temp_hp,
            excluded_values=(current_stance, temp_stance, current_jing, current_qi,
                             current_shen, current_yin, current_yang, current_dao, hit_dice_current),
        )
        if prepared is not None:
            if refresh_live_views:
                self._refresh_live_character_views(prepared)
            return prepared
        from .character_request_context import _begin_checked_hp_authority
        hp_observation = _begin_checked_hp_authority(
            self, record,
            hp_values=(current_hp, hp_delta, temp_hp, temp_hp_delta),
            excluded_values=(current_stance, temp_stance, current_jing, current_qi,
                             current_shen, current_yin, current_yang, current_dao, hit_dice_current),
            clear_temp_hp=clear_temp_hp,
        )
        if current_hp is not None or hp_delta is not None:
            checked_hp_authority = self._require_field(record, "stats.max_hp")
            if hp_observation is not None:
                hp_observation.bind_checked_hp(checked_hp_authority)
            del checked_hp_authority
        if hit_dice_current:
            for faces in hit_dice_current:
                self._require_resource(record, "hit_die", str(faces))
        state = deepcopy(record.state_record.state)
        self._apply_vitals_update(
            state,
            current_hp=current_hp,
            temp_hp=temp_hp,
            hp_delta=hp_delta,
            temp_hp_delta=temp_hp_delta,
            clear_temp_hp=clear_temp_hp,
        )
        if hit_dice_current is not None and not xianxia:
            authority = self.current_authority(record)
            state = (set_hit_dice_current_values(record.definition, state, hit_dice_current)
                     if authority is None else set_verified_hit_dice_current_values(
                         record.definition, state, hit_dice_current,
                         self._verified_hit_die_faces(record.definition, state, authority)))
        if xianxia:
            self._apply_xianxia_stance_update(
                state,
                current_stance=current_stance,
                temp_stance=temp_stance,
            )
            self._apply_xianxia_energy_update(
                state,
                current_jing=current_jing,
                current_qi=current_qi,
                current_shen=current_shen,
            )
            self._apply_xianxia_yin_yang_update(
                state,
                current_yin=current_yin,
                current_yang=current_yang,
            )
            self._apply_xianxia_dao_update(
                state,
                current_dao=current_dao,
            )
        state = self._apply_final_hp_transition(record, state)
        saved = self._replace_state(
            record,
            state,
            expected_revision=expected_revision,
            updated_by_user_id=updated_by_user_id,
            commit=commit and not refresh_live_views,
        )
        if refresh_live_views:
            self._refresh_live_character_views(saved)
        return saved

    @staticmethod
    def _refresh_live_character_views(saved: CharacterStateRecord) -> None:
        from flask import current_app

        # Both revision changes share the Character writer's reservation.
        extensions = current_app.extensions
        extensions["campaign_combat_service"].mark_character_state_changed(
            saved.campaign_slug, updated_by_user_id=saved.updated_by_user_id, commit=False,
        )
        extensions["campaign_session_service"].bump_live_state_revision(
            saved.campaign_slug, updated_by_user_id=saved.updated_by_user_id, commit=False,
        )

    def update_xianxia_dying_rounds(
        self,
        record: CharacterRecord,
        *,
        expected_revision: int,
        dying_rounds_remaining: Any,
        updated_by_user_id: int | None = None,
    ) -> CharacterStateRecord:
        if not is_xianxia_system(record.definition.system):
            raise ValueError("Dying Rounds are only supported for Xianxia characters.")
        value = normalize_xianxia_dying_rounds(dying_rounds_remaining)
        state = deepcopy(record.state_record.state)
        state.setdefault("xianxia", {})["dying_rounds_remaining"] = value
        return self._replace_state(
            record,
            state,
            expected_revision=expected_revision,
            updated_by_user_id=updated_by_user_id,
        )

    def update_xianxia_active_state(
        self,
        record: CharacterRecord,
        *,
        expected_revision: int,
        active_stance_name: Any | None = None,
        active_aura_name: Any | None = None,
        updated_by_user_id: int | None = None,
    ) -> CharacterStateRecord:
        if not is_xianxia_system(record.definition.system):
            raise ValueError(
                "Active Stance and Aura state is only supported for Xianxia characters."
            )

        state = deepcopy(record.state_record.state)
        self._apply_xianxia_active_state_update(
            state,
            active_stance_name=active_stance_name,
            active_aura_name=active_aura_name,
        )
        return self._replace_state(
            record,
            state,
            expected_revision=expected_revision,
            updated_by_user_id=updated_by_user_id,
        )

    def update_feature_state(
        self,
        record: CharacterRecord,
        feature_key: str,
        *,
        expected_revision: int,
        enabled: bool,
        updated_by_user_id: int | None = None,
    ) -> CharacterStateRecord:
        normalized_key = self._normalize_feature_state_key(feature_key)
        if normalized_key == "arcane_armor" and not self._record_has_feature(record, "arcane armor"):
            raise ValueError("Arcane Armor state is only available for Armorer sheets with Arcane Armor.")

        state = deepcopy(record.state_record.state)
        feature_states = dict(state.get("feature_states") or {})
        feature_state = dict(feature_states.get(normalized_key) or {})
        feature_state["enabled"] = bool(enabled)
        feature_states[normalized_key] = feature_state
        state["feature_states"] = feature_states
        return self._replace_state(
            record,
            state,
            expected_revision=expected_revision,
            updated_by_user_id=updated_by_user_id,
        )

    def update_divine_avatar_form(
        self,
        record: CharacterRecord,
        form_key: str,
        action: str,
        *,
        expected_revision: int,
        combat_turn_token: str = "",
        combat_revision: int | None = None,
        confirmed: bool = False,
        resolution_id: str = "",
        radiant_damage_applied: Any | None = None,
        correction: dict[str, Any] | None = None,
        proposed_state_validator: Callable[[dict[str, Any]], None] | None = None,
        proposed_state_validator_factory: Callable[
            [CharacterRecord, str], Callable[[dict[str, Any]], None] | None
        ] | None = None,
        updated_by_user_id: int | None = None,
        commit: bool = True,
        refresh_live_views: bool = False,
    ) -> CharacterStateRecord:
        definition = record.definition
        from .committed_publication import active
        activated = active()
        if activated and str(action or "").strip().lower().replace("-", "_") in DIVINE_AVATAR_CURRENT_SOURCE_ACTIONS:
            authority = self.current_authority(record)
            if authority is None:
                raise ValueError("Divine Avatar Form source authority is unavailable.")
            definition = authority.effective_definition(record.definition)
            definition.features = [
                feature for feature in definition.features
                if isinstance(feature, dict)
                and not feature.get("mechanics_suppressed")
                and authority.status_for("feature", str(feature.get("id") or "")) == "VERIFIED"
            ]
            max_hp_status = authority.field_status("stats.max_hp")
            if not max_hp_status.is_effective:
                raise ValueError("Character HP needs manager repair before Divine Avatar automation.")
            definition.stats["max_hp"] = max_hp_status.effective
        elif not activated and is_dnd_5e_system(definition.system):
            maximum = definition.stats.get("max_hp")
            if type(maximum) is int:
                effective = effective_recoverable_max_hp(definition.stats, maximum)
                if effective != maximum:
                    definition = replace(definition, stats={**definition.stats, "max_hp": effective})
        if proposed_state_validator_factory is not None or proposed_state_validator is not None:
            factory = (self.divine_avatar_validator_factory if activated
                       else proposed_state_validator_factory)
            if activated and factory is None:
                raise ValueError("Current Divine Avatar source validation is unavailable.")
            if factory is not None:
                proposed_state_validator = factory(record, action)
        transition = transition_divine_avatar_form(
            definition,
            record.state_record.state,
            form_key,
            action,
            combat_turn_token=combat_turn_token,
            combat_revision=combat_revision,
            confirmed=confirmed,
            resolution_id=resolution_id,
            radiant_damage_applied=radiant_damage_applied,
            correction=correction,
        )
        if not transition.changed:
            if expected_revision != record.state_record.revision:
                raise CharacterStateConflictError("Character state changed before the requested action.")
            return self.state_store.require_writable_state(
                record.definition,
                expected_revision=expected_revision,
            )
        if proposed_state_validator is not None:
            proposed_state_validator(deepcopy(transition.state))
        saved = self._replace_state(
            record,
            transition.state,
            expected_revision=expected_revision,
            updated_by_user_id=updated_by_user_id,
            commit=commit and not refresh_live_views,
        )
        if refresh_live_views:
            self._refresh_live_character_views(saved)
        return saved

    def update_resource(
        self,
        record: CharacterRecord,
        resource_id: str,
        *,
        expected_revision: int,
        current: Any | None = None,
        delta: Any | None = None,
        updated_by_user_id: int | None = None,
    ) -> CharacterStateRecord:
        from .prepared_character_writes import try_write_resource
        prepared = try_write_resource(self, record, resource_id,
            expected_revision=expected_revision, current=current, delta=delta,
            updated_by_user_id=updated_by_user_id)
        if prepared is not None:
            return prepared
        authority = self._require_resource(record, "resource", str(resource_id).strip())
        state = deepcopy(record.state_record.state)
        self._apply_resource_update(state, resource_id, current=current, delta=delta)
        proof = self._arcane_recovery_response_basis(record, resource_id, authority, expected_revision, delta)
        saved = self._replace_state(
            record,
            state,
            expected_revision=expected_revision,
            updated_by_user_id=updated_by_user_id,
        )
        if proof is not None and saved.state == state:
            from flask import g
            g.character_resource_delta_basis = saved, proof
        return saved

    def _arcane_recovery_response_basis(self, record, resource_id, authority, expected_revision, delta):
        """Capture one native-owned independent counter before the existing CAS."""
        from flask import has_request_context, request

        if (resource_id != "arcane-recovery" or delta is not None or not has_request_context()
                or request.method != "POST" or request.endpoint != "character_session_resource"
                or request.headers.get("X-Character-Save-Ack") != "resource-v2" or request.args
                or request.form.getlist("mode") != ["read"] or request.form.getlist("page") != ["quick"]
                or request.form.getlist("expected_revision") != [str(expected_revision)]
                or len(request.form.getlist("current")) != 1
                or set(request.form) - {"_csrf_token", "expected_revision", "mode", "page", "current"}):
            return None

        from .character_request_context import can_reuse_checked_resource_authority
        from .managed_resource_registry import managed_resource_feature_identity, resolve_managed_resource_family_and_member
        from .prepared_character_resources import _dependent_resource_ids
        from .prepared_counter_capability import is_independent_remaining_counter

        connection = self.state_store_connection()
        if (not source_writer_reserved(connection) or record.committed_revision is None
                or not can_reuse_checked_resource_authority(self, authority)):
            return None
        features = record.definition.features
        rows = record.state_record.state.get("resources")
        profile = record.definition.profile
        classes = profile.get("classes")
        if (profile.get("subclass_ref") or profile.get("subclass_name")
                or type(features) is not list or type(rows) is not list or type(classes) is not list or len(classes) != 1
                or any(type(value) is not dict for value in [*features, *rows, *classes])):
            return None
        sources = [feature.get("systems_ref") for feature in features]
        class_source = classes[0].get("systems_ref")
        recovery_key = "dnd-5e|classfeature|phb|arcanerecovery-wizard-phb-1"
        casting_key = "dnd-5e|classfeature|phb|spellcasting-wizard-phb-1"
        if (type(class_source) is not dict or class_source.get("entry_key") != "dnd-5e|class|phb|wizard"
                or classes[0].get("subclass_ref") or classes[0].get("subclass_name")
                or len(sources) != 2 or any(type(ref) is not dict for ref in sources)
                or {ref.get("entry_key") for ref in sources if type(ref.get("entry_key")) is str}
                    != {recovery_key, casting_key}
                or any(feature.get("page_ref") or feature.get("mechanics_suppressed")
                       or authority.status_for("feature", feature.get("id")) != "VERIFIED" for feature in features)):
            return None
        matching = [feature for feature in features if feature.get("tracker_ref") == resource_id]
        matching_rows = [row for row in rows if row.get("id") == resource_id]
        if len(matching) != 1 or len(matching_rows) != 1:
            return None
        feature, row = matching[0], matching_rows[0]
        if feature["systems_ref"].get("entry_key") != recovery_key or authority.grants:
            return None
        # This is native display of a committed count for the closed stock Wizard
        # model. Neither retained feature supplies mechanics grants. Wizard
        # recovery guidance uses class level only, and slot dependencies below
        # must leave this counter unreferenced. This proof issues no prepared plan.
        identity = managed_resource_feature_identity(feature)
        _, member = resolve_managed_resource_family_and_member(feature)
        tracker = member.get("tracker") if member else None
        status = authority.resource_status("resource", resource_id)
        dependencies = _dependent_resource_ids(authority)
        if (not identity or identity[1] not in authority.verified_class_rows
                or not tracker or not is_independent_remaining_counter(tracker.get("counter_capability"))
                or dependencies is None or resource_id in dependencies
                or not status.is_effective or status.reason != "derived_from_current_managed_owner"
                or type(status.effective) is not dict or status.effective.get("id") != resource_id
                or status.effective.get("class_row_id") != identity[1]
                or type(row.get("max")) is not int or row["max"] != 1 or status.effective.get("max") != row["max"]
                or row.get("reset_on") != status.effective.get("reset_on")
                or row.get("reset_to") != status.effective.get("reset_to")
                or any(link["tracker_id"] == resource_id for link in authority.tracker_associations)):
            return None
        if connection.execute(
            "SELECT 1 FROM campaign_rules_selections WHERE campaign_slug=? AND enabled=1",
            (record.definition.campaign_slug,),
        ).fetchone() is not None:
            return None
        return connection, connection.execute("PRAGMA main.data_version").fetchone()[0], record.committed_revision

    def update_spell_slots(
        self,
        record: CharacterRecord,
        level: int,
        *,
        slot_lane_id: str = "",
        expected_revision: int,
        used: Any | None = None,
        delta_used: Any | None = None,
        updated_by_user_id: int | None = None,
    ) -> CharacterStateRecord:
        from .prepared_character_writes import try_write_spell_slots
        prepared = try_write_spell_slots(
            self, record, level, slot_lane_id=slot_lane_id,
            expected_revision=expected_revision, used=used, delta_used=delta_used,
            updated_by_user_id=updated_by_user_id,
        )
        if prepared is not None:
            return prepared
        authority = self._require_resource(record, "spell_slot", f"{normalize_spell_slot_lane_id(slot_lane_id)}:{int(level)}")
        from .character_spell_slots import (spell_slot_contributions, spend_slot_contribution, slot_grant_intent)
        from .character_request_context import can_reuse_checked_resource_authority
        if not can_reuse_checked_resource_authority(self, authority):
            authority = self.current_authority(record)
        lane = normalize_spell_slot_lane_id(slot_lane_id)
        pools = [pool for pool in spell_slot_contributions(record.definition.spellcasting,
            record.state_record.state, authority) if pool["id"] == lane]
        if len(pools) == 1 and pools[0]["source_kind"] != "class":
            if used is not None or delta_used is None:
                raise ValueError("Granted slots are spent explicitly; their capacity is not restored by a usage edit.")
            if type(delta_used) is str and delta_used.isascii() and delta_used.isdecimal() and len(delta_used) <= 10:
                delta_used = int(delta_used)
            state = spend_slot_contribution(record.state_record.state, record.definition.spellcasting,
                authority, lane, int(level), count=delta_used)
            intent = slot_grant_intent(record.state_record.state, state,
                {"kind": "spend", "pool_id": lane, "level": int(level), "count": delta_used})
            return self._replace_state(record, state, expected_revision=expected_revision,
                updated_by_user_id=updated_by_user_id, slot_grant_intent=intent)
        state = deepcopy(record.state_record.state)
        self._apply_spell_slots_update(
            state,
            level,
            spellcasting=record.definition.spellcasting,
            slot_lane_id=slot_lane_id,
            used=used,
            delta_used=delta_used,
        )
        return self._replace_state(
            record,
            state,
            expected_revision=expected_revision,
            updated_by_user_id=updated_by_user_id,
        )

    def flexible_casting(
        self, record: CharacterRecord, *, direction: str, slot_level: Any,
        slot_lane_id: str = "", expected_revision: int, updated_by_user_id: int | None = None,
    ) -> CharacterStateRecord:
        from .committed_publication import active
        if not active() or not is_dnd_5e_system(record.definition.system):
            raise ValueError("Flexible Casting requires current source-owned DND-5E state.")
        from .character_flexible_casting import prepare_conversion
        state, intent = prepare_conversion(record.state_record.state, record.definition,
            self.current_authority(record), direction, slot_level, slot_lane_id)
        return self._replace_state(record, state, expected_revision=expected_revision,
            updated_by_user_id=updated_by_user_id, slot_grant_intent=intent)

    def use_spell_slot_item_action(
        self,
        record: CharacterRecord,
        action: dict[str, Any],
        *,
        choice_id: str,
        slot_level: int,
        slot_lane_id: str = "",
        expected_revision: int,
        updated_by_user_id: int | None = None,
    ) -> CharacterStateRecord:
        action_payload = dict(action or {})
        from .committed_publication import active
        if active():
            if self.item_action_resolver is None:
                raise ValueError("Current item action proof is unavailable.")
            action_id = str(action_payload.get("id") or "").strip()
            current_action = self.item_action_resolver(record, action_id)
            if current_action != action_payload:
                raise CharacterStateConflictError(
                    "Item action source changed. Refresh before using it."
                )
            action_payload = current_action
        if str(action_payload.get("kind") or "").strip() != "spell_slot_item_attack":
            raise ValueError("Choose a modeled spell-slot item action.")
        if not bool(action_payload.get("enabled")):
            reason = str(action_payload.get("disabled_reason") or "").strip()
            raise ValueError(reason or "That item action is not currently available.")

        clean_choice_id = str(choice_id or "").strip()
        supported_choice_ids = {
            str(choice_payload.get("id") or "").strip()
            for choice in list(action_payload.get("choices") or [])
            if isinstance(choice, dict)
            for choice_payload in [dict(choice or {})]
            if bool(choice_payload.get("is_supported")) and str(choice_payload.get("id") or "").strip()
        }
        if not clean_choice_id or clean_choice_id not in supported_choice_ids:
            raise ValueError("Choose a modeled item-action option.")

        clean_lane_id = normalize_spell_slot_lane_id(slot_lane_id)
        selected_option = next(
            (
                dict(option or {})
                for option in list(action_payload.get("slot_options") or [])
                if int(dict(option or {}).get("level") or 0) == int(slot_level)
                and normalize_spell_slot_lane_id(dict(option or {}).get("slot_lane_id")) == clean_lane_id
            ),
            None,
        )
        if selected_option is None:
            raise ValueError("Choose a valid spell slot for this item action.")
        self._require_resource(record, "spell_slot", f"{clean_lane_id}:{int(slot_level)}")

        from .character_spell_slots import (SLOT_GRANTS_KEY, spend_slot_contribution, slot_grant_intent)
        authority = self.current_authority(record)
        state = spend_slot_contribution(record.state_record.state, record.definition.spellcasting,
            authority, clean_lane_id, int(slot_level))
        intent = (slot_grant_intent(record.state_record.state, state,
            {"kind": "spend", "pool_id": clean_lane_id, "level": int(slot_level), "count": 1})
            if state.get(SLOT_GRANTS_KEY, []) != record.state_record.state.get(SLOT_GRANTS_KEY, []) else None)
        return self._replace_state(
            record,
            state,
            expected_revision=expected_revision,
            updated_by_user_id=updated_by_user_id,
            slot_grant_intent=intent,
        )

    def update_inventory_quantity(
        self,
        record: CharacterRecord,
        item_id: str,
        *,
        expected_revision: int,
        quantity: Any | None = None,
        delta: Any | None = None,
        updated_by_user_id: int | None = None,
    ) -> CharacterStateRecord:
        # Optional exact-current worker proof. Unsupported/custom dispatch keeps
        # the original native body, before its scalar or authority is entered.
        from flask import g, has_request_context
        if has_request_context() and getattr(g, "prepared_inventory_quantity_invocation", None) is not None:
            # Resolve only the retained authentic completed app's raw namespace.
            quantity_app_namespace = (_INVENTORY_APP_NAMESPACE
                if _INVENTORY_APP_NAMESPACE is not None and _INVENTORY_PACKAGE_NAMESPACE is not None
                and _inventory_sys.modules is _INVENTORY_SYS_MODULES
                and _INVENTORY_SYS_MODULES.get("player_wiki.app") is _INVENTORY_APP
                and _INVENTORY_SYS_MODULES.get("player_wiki") is _INVENTORY_PACKAGE
                and vars(_INVENTORY_APP) is _INVENTORY_APP_NAMESPACE
                and vars(_INVENTORY_PACKAGE) is _INVENTORY_PACKAGE_NAMESPACE
                and _INVENTORY_PACKAGE_NAMESPACE.get("app") is _INVENTORY_APP else None)
            quantity_original_module = globals().get("_INVENTORY_ORIGINAL_QUANTITY_MODULE")
            quantity_module = (quantity_app_namespace.get("_native_inventory_quantity_write_module")
                if quantity_app_namespace is not None else None)
            quantity_namespace = None
            if (type(quantity_original_module) is _InventoryModuleType
                    and quantity_module is quantity_original_module
                    and type(quantity_module) is _InventoryModuleType
                    and _INVENTORY_SYS_MODULES.get("player_wiki.prepared_character_inventory_writes") is quantity_module
                    and _INVENTORY_PACKAGE_NAMESPACE.get("prepared_character_inventory_writes") is quantity_module):
                quantity_namespace = vars(quantity_module)
                if (quantity_namespace.get("_OWN_MODULE") is not quantity_module
                        or quantity_namespace.get("_OWN_NAMESPACE") is not quantity_namespace):
                    quantity_namespace = None
            quantity_original = None
            if quantity_namespace is not None:
                quantity_records = quantity_namespace.get("_ORIGINAL_SELF_RECIPES")
                if type(quantity_records) is tuple and quantity_records is quantity_namespace.get("_SELF_RECIPES"):
                    quantity_originals = [row[1] for row in quantity_records
                        if type(row) is tuple and len(row) == 2 and type(row[0]) is str
                        and row[0] == "try_write_quantity"]
                    if len(quantity_originals) == 1:
                        quantity_original = quantity_originals[0]
            quantity_abi = (quantity_app_namespace.get("_NATIVE_INVENTORY_QUANTITY_WRITE")
                if quantity_namespace is not None else None)
            quantity_callback = None
            quantity_callback_ready = False
            if (type(quantity_original) is tuple and len(quantity_original) == 8
                    and quantity_original[5] is quantity_namespace
                    and type(quantity_original[0]) is _InventoryFunctionType):
                quantity_callback = quantity_original[0]
                quantity_callback_ready = (quantity_namespace.get("try_write_quantity") is quantity_callback
                    and type(quantity_abi) is tuple and len(quantity_abi) == 6 and quantity_abi[0] is quantity_module
                    and quantity_abi[1] is quantity_callback and quantity_abi[2] is quantity_original[1]
                    and quantity_abi[3] is quantity_original[2] and quantity_abi[4] is quantity_original[3]
                    and quantity_abi[5] is quantity_original
                    and _inventory_recipe_matches(quantity_original, quantity_callback))
            if quantity_callback_ready:
                prepared = quantity_callback(self, record, item_id, expected_revision=expected_revision,
                    quantity=quantity, delta=delta, updated_by_user_id=updated_by_user_id)
                if prepared is not None:
                    return prepared
        state = deepcopy(record.state_record.state)
        self._apply_inventory_quantity_update(state, item_id, quantity=quantity, delta=delta)
        return self._replace_state(
            record,
            state,
            expected_revision=expected_revision,
            updated_by_user_id=updated_by_user_id,
        )

    def item_spell_action(
        self, record: CharacterRecord, item_id: str, *, operation: str,
        expected_revision: int, values: dict[str, Any], manager_authorized: bool = False,
        updated_by_user_id: int | None = None,
    ) -> CharacterStateRecord:
        from .committed_publication import active
        if not active() or not is_dnd_5e_system(record.definition.system):
            raise ValueError("Item spell actions require current source-owned DND-5E state.")
        if type(updated_by_user_id) is not int or updated_by_user_id < 1:
            raise ValueError("Item spell actions require an authenticated actor.")
        from .character_item_casting import prepare_operation, integer
        import uuid
        kinds = {"item_cast": "cast", "storage_initialize": "initialize", "storage_store": "store",
                 "storage_external": "observe_external", "storage_release": "release"}
        if operation not in kinds:
            raise ValueError("Choose a supported item spell action.")
        kind = kinds[operation]
        params = {"kind": kind, "item_id": item_id}
        if kind == "cast":
            params.update(mode_id=values.get("mode_id"), confirm_trigger=values.get("confirm_trigger") is True)
        if kind in {"cast", "store", "observe_external"}:
            params.update(slot_level=values.get("slot_level"), slot_lane_id=values.get("slot_lane_id", ""))
        if kind in {"store", "observe_external"}:
            params["stored_id"] = uuid.uuid4().hex
        if kind == "store":
            params["choice_id"] = values.get("choice_id")
        if kind == "release":
            params["stored_id"] = values.get("stored_id")
        if kind in {"initialize", "observe_external"}:
            if manager_authorized is not True or values.get("confirm_observation") is not True:
                raise ValueError("A manager must explicitly confirm the actual storage observation.")
            params["manager_confirmed"] = True
        if kind == "observe_external":
            params.update(spell_entry_key=values.get("spell_entry_key"), caster=values.get("caster"), metrics={
                "ability": values.get("ability"), "ability_modifier": integer(values.get("ability_modifier"), -10, 30),
                "save_dc": integer(values.get("save_dc"), 0, 99), "attack_bonus": integer(values.get("attack_bonus"), -30, 99)})
        authority = self.current_authority(record)
        if kind == "observe_external":
            authority = self._bind_external_spell_observation(record, authority, params)
        state, intent = prepare_operation(record.state_record.state, record.definition, authority, params)
        return self._replace_state(record, state, expected_revision=expected_revision,
            updated_by_user_id=updated_by_user_id, item_spell_intent=intent)

    def _bind_external_spell_observation(self, record, authority, params):
        from .auth import get_systems_service
        from .character_item_casting import bind_external_observation

        if not source_writer_reserved(self.state_store_connection()):
            raise CharacterStateConflictError("Character source writer reservation is unavailable.")
        return bind_external_observation(authority, record.definition, params, get_systems_service())

    def artificer_assignment_action(
        self, record: CharacterRecord, *, expected_revision: int,
        values: dict[str, Any], updated_by_user_id: int | None = None,
    ) -> CharacterStateRecord:
        from .committed_publication import active
        from .auth import get_systems_service
        from .character_artificer_assignments import prepare_operation
        if (not active() or not is_dnd_5e_system(record.definition.system)
                or type(updated_by_user_id) is not int or updated_by_user_id < 1
                or type(expected_revision) is not int or expected_revision < 1
                or expected_revision != record.state_record.revision
                or type(values) is not dict):
            raise ValueError("Assignments require the current character, an authenticated player and exact state revision.")
        authority = self.current_authority(record)
        state, intent = prepare_operation(record.state_record.state, record.definition,
            authority, get_systems_service(), values, actor_id=updated_by_user_id,
            state_revision=expected_revision)
        return self._replace_state(record, state, expected_revision=expected_revision,
            updated_by_user_id=updated_by_user_id, assignment_intent=intent)

    def prepared_item_action(
        self, record: CharacterRecord, item_id: str, *, operation: str,
        expected_revision: int, values: dict[str, Any], manager_authorized: bool = False,
        updated_by_user_id: int | None = None,
    ) -> CharacterStateRecord:
        from .committed_publication import active
        from .character_item_prepared import OPERATIONS, prepare_operation
        from .character_item_casting import integer
        if (not active() or not is_dnd_5e_system(record.definition.system)
                or type(updated_by_user_id) is not int or updated_by_user_id < 1
                or type(expected_revision) is not int or expected_revision < 1):
            raise ValueError("Prepared ammunition requires its authenticated actor, current source and exact state revision.")
        if type(operation) is not str or operation not in OPERATIONS or type(values) is not dict:
            raise ValueError("Choose one supported prepared-ammunition operation.")
        params = {"item_id": item_id, "operation": operation}
        if operation == "prepared_observe":
            if manager_authorized is not True or values.get("confirm_observation") is not True:
                raise ValueError("A manager must confirm the actual first load observation.")
            kind = values.get("load_kind")
            level = values.get("slot_level")
            params.update(manager_confirmed=True, load_kind=kind, choice_id=values.get("choice_id", ""),
                slot_level=None if level in (None, "") else integer(level, 1, 9))
        elif operation == "prepared_load":
            params.update(confirm_reload=values.get("confirm_reload") is True, choice_id=values.get("choice_id"),
                slot_level=integer(values.get("slot_level"), 1, 9), slot_lane_id=values.get("slot_lane_id"))
        else:
            params["confirm_discharge"] = values.get("confirm_discharge") is True
        authority = self.current_authority(record)
        state, intent = prepare_operation(record.state_record.state, record.definition, authority, params)
        return self._replace_state(record, state, expected_revision=expected_revision,
            updated_by_user_id=updated_by_user_id, prepared_item_intent=intent)

    def use_item_action(
        self, record: CharacterRecord, item_id: str, *, expected_revision: int,
        confirm_attack: bool = False, reaction_values: dict[str, Any] | None = None,
        updated_by_user_id: int | None = None,
    ) -> CharacterStateRecord:
        from .committed_publication import active
        if not active() or not is_dnd_5e_system(record.definition.system):
            raise ValueError("Noncasting item actions require current source-owned DND-5E state.")
        if (type(updated_by_user_id) is not int or updated_by_user_id < 1
                or type(expected_revision) is not int or expected_revision < 1):
            raise ValueError("An item action requires an authenticated actor and exact state revision.")
        from .character_item_actions import prepare_operation
        authority = self.current_authority(record)
        if reaction_values is not None:
            if confirm_attack is not False or type(reaction_values) is not dict or set(reaction_values) != {"confirm_reaction", "trigger", "target_kind"}:
                raise ValueError("Use one distinct confirmed reaction, without an attack-d20 choice.")
            params = {"item_id": item_id, **reaction_values}
        else:
            params = {"item_id": item_id, "confirm_attack": confirm_attack}
        state, intent = prepare_operation(record.state_record.state, record.definition, authority, params)
        return self._replace_state(record, state, expected_revision=expected_revision,
            updated_by_user_id=updated_by_user_id, item_action_intent=intent)

    def update_item_uses(
        self, record: CharacterRecord, item_id: str, *, expected_revision: int,
        current: Any, confirm_unrecorded: bool = False, manager_authorized: bool = False,
        updated_by_user_id: int | None = None,
    ) -> CharacterStateRecord:
        if not is_dnd_5e_system(record.definition.system):
            raise ValueError("This item-use action applies only to DND-5E.")
        authority = self.current_authority(record)
        if authority is None:
            raise ValueError("Current item source authority is required before recording uses.")
        rule = authority.item_counter_rule(record.definition, item_id)
        if rule is None:
            raise ValueError("The exact physical item/use source needs repair.")
        from .character_item_capabilities import known_counter
        state = deepcopy(record.state_record.state)
        rows = [row for row in state.get("inventory", []) if isinstance(row, dict) and row.get("id") == item_id]
        if len(rows) != 1:
            raise ValueError("The physical item identity is ambiguous.")
        row = rows[0]
        initial = row.get("charges_current") is None and row.get("charges_max") is None
        if initial:
            if confirm_unrecorded is not True or manager_authorized is not True:
                raise ValueError("A manager must explicitly confirm this item's unrecorded current uses.")
        elif confirm_unrecorded or not known_counter(row, rule["maximum"]):
            raise ValueError("The existing item-use observations need a separate repair.")
        elif not authority.resource_status("item_charge", item_id).is_effective:
            raise ValueError("The item-use owner changed. Refresh before saving.")
        if type(current) is str and current.isascii() and current.isdecimal() and len(current) <= 4:
            current = int(current)
        if type(current) is not int or not 0 <= current <= rule["maximum"]:
            raise ValueError("Current item uses must be a whole number within the source capacity.")
        row["charges_current"] = current
        row["charges_max"] = rule["maximum"]
        return self._replace_state(record, state, expected_revision=expected_revision,
            updated_by_user_id=updated_by_user_id,
            initial_item_charge_id=item_id if initial else None)

    def add_xianxia_inventory_item(
        self,
        record: CharacterRecord,
        item: dict[str, Any],
        *,
        expected_revision: int,
        updated_by_user_id: int | None = None,
    ) -> CharacterStateRecord:
        self._require_xianxia_record(record)
        state = deepcopy(record.state_record.state)
        state = self._normalize_xianxia_inventory_state_payload(state)
        self._apply_xianxia_inventory_add_item(state, item)
        return self._replace_state(
            record,
            state,
            expected_revision=expected_revision,
            updated_by_user_id=updated_by_user_id,
        )

    def update_xianxia_inventory_item(
        self,
        record: CharacterRecord,
        item_id: str,
        item: dict[str, Any],
        *,
        expected_revision: int,
        updated_by_user_id: int | None = None,
    ) -> CharacterStateRecord:
        self._require_xianxia_record(record)
        state = deepcopy(record.state_record.state)
        state = self._normalize_xianxia_inventory_state_payload(state)
        self._apply_xianxia_inventory_edit_item(state, item_id, item)
        return self._replace_state(
            record,
            state,
            expected_revision=expected_revision,
            updated_by_user_id=updated_by_user_id,
        )

    def remove_xianxia_inventory_item(
        self,
        record: CharacterRecord,
        item_id: str,
        *,
        expected_revision: int,
        updated_by_user_id: int | None = None,
    ) -> CharacterStateRecord:
        self._require_xianxia_record(record)
        state = deepcopy(record.state_record.state)
        state = self._normalize_xianxia_inventory_state_payload(state)
        self._apply_xianxia_inventory_remove_item(state, item_id)
        return self._replace_state(
            record,
            state,
            expected_revision=expected_revision,
            updated_by_user_id=updated_by_user_id,
        )

    def update_xianxia_inventory_quantity(
        self,
        record: CharacterRecord,
        item_id: str,
        *,
        expected_revision: int,
        quantity: Any | None = None,
        delta: Any | None = None,
        updated_by_user_id: int | None = None,
    ) -> CharacterStateRecord:
        self._require_xianxia_record(record)
        state = deepcopy(record.state_record.state)
        state = self._normalize_xianxia_inventory_state_payload(state)
        self._apply_xianxia_inventory_quantity_update(state, item_id, quantity=quantity, delta=delta)
        return self._replace_state(
            record,
            state,
            expected_revision=expected_revision,
            updated_by_user_id=updated_by_user_id,
        )

    def update_xianxia_inventory_equipped_state(
        self,
        record: CharacterRecord,
        item_id: str,
        *,
        expected_revision: int,
        is_equipped: bool,
        updated_by_user_id: int | None = None,
    ) -> CharacterStateRecord:
        self._require_xianxia_record(record)
        state = deepcopy(record.state_record.state)
        state = self._normalize_xianxia_inventory_state_payload(state)
        self._apply_xianxia_inventory_equipped_state(state, item_id, is_equipped)
        return self._replace_state(
            record,
            state,
            expected_revision=expected_revision,
            updated_by_user_id=updated_by_user_id,
        )

    def update_currency(
        self,
        record: CharacterRecord,
        *,
        expected_revision: int,
        values: dict[str, Any],
        delta: Any | None = None,
        updated_by_user_id: int | None = None,
    ) -> CharacterStateRecord:
        state = deepcopy(record.state_record.state)
        xianxia = is_xianxia_system(record.definition.system)
        intent = parse_currency_intent(values, delta, denominations=XIANXIA_CURRENCY_KEYS if xianxia else DND_CURRENCY_KEYS)
        if isinstance(intent, CurrencyDelta):
            owner = (state.get("xianxia") or {}) if xianxia else state
            balance = int((owner.get("currency") or {}).get(intent.denomination) or 0)
            intent = {intent.denomination: max(0, balance + intent.amount)}
        if xianxia:
            self._apply_xianxia_currency_update(state, values=intent)
        else:
            self._apply_currency_update(state, values=intent)
        return self._replace_state(
            record,
            state,
            expected_revision=expected_revision,
            updated_by_user_id=updated_by_user_id,
        )

    def update_player_notes(
        self,
        record: CharacterRecord,
        *,
        expected_revision: int,
        notes_markdown: str,
        updated_by_user_id: int | None = None,
    ) -> CharacterStateRecord:
        from .prepared_character_writes import try_write_player_notes
        prepared_result = try_write_player_notes(self, record,
            expected_revision=expected_revision, notes_markdown=notes_markdown,
            updated_by_user_id=updated_by_user_id)
        if prepared_result is not None:
            return prepared_result
        state = deepcopy(record.state_record.state)
        self._apply_player_notes_update(state, notes_markdown=notes_markdown)
        return self._replace_state(
            record,
            state,
            expected_revision=expected_revision,
            updated_by_user_id=updated_by_user_id,
        )

    def update_personal_details(
        self,
        record: CharacterRecord,
        *,
        expected_revision: int,
        physical_description_markdown: str | None = None,
        background_markdown: str | None = None,
        updated_by_user_id: int | None = None,
    ) -> CharacterStateRecord:
        state = deepcopy(record.state_record.state)
        if physical_description_markdown is None and background_markdown is None:
            raise CharacterStateValidationError("Supply a Personal field to edit.")
        self._apply_personal_details_update(
            state,
            physical_description_markdown=physical_description_markdown,
            background_markdown=background_markdown,
        )
        return self._replace_state(
            record,
            state,
            expected_revision=expected_revision,
            updated_by_user_id=updated_by_user_id,
        )

    def save_character_sheet_edit(
        self,
        record: CharacterRecord,
        *,
        expected_revision: int,
        vitals: dict[str, Any] | None = None,
        resources: list[dict[str, Any]] | None = None,
        spell_slots: list[dict[str, Any]] | None = None,
        inventory: list[dict[str, Any]] | None = None,
        currency: dict[str, Any] | None = None,
        notes: dict[str, Any] | None = None,
        personal: dict[str, Any] | None = None,
        updated_by_user_id: int | None = None,
    ) -> CharacterStateRecord:
        # The first Character-page batch-save contract is absolute-value only.
        state = deepcopy(record.state_record.state)
        applied_changes = False

        if vitals is not None:
            if not isinstance(vitals, dict):
                raise TypeError("Sheet edit vitals must be an object.")
            if any(key in vitals for key in ("hp_delta", "temp_hp_delta", "clear_temp_hp")):
                raise ValueError("Sheet edit vitals must use absolute current values, not delta actions.")
            if "current_hp" in vitals or "temp_hp" in vitals:
                if "current_hp" in vitals:
                    self._require_field(record, "stats.max_hp")
                self._apply_vitals_update(
                    state,
                    current_hp=vitals.get("current_hp"),
                    temp_hp=vitals.get("temp_hp"),
                )
                applied_changes = True

        if resources is not None:
            if not isinstance(resources, list):
                raise TypeError("Sheet edit resources must be a list.")
            for entry in resources:
                if not isinstance(entry, dict):
                    raise TypeError("Each sheet edit resource row must be an object.")
                resource_id = str(entry.get("id") or "").strip()
                if not resource_id:
                    raise ValueError("Each sheet edit resource row needs an id.")
                if "delta" in entry:
                    raise ValueError("Sheet edit resources must use absolute current values, not delta actions.")
                if "current" not in entry:
                    raise ValueError(f"Sheet edit resource '{resource_id}' is missing a current value.")
                self._require_resource(record, "resource", resource_id)
                self._apply_resource_update(state, resource_id, current=entry.get("current"))
                applied_changes = True

        if spell_slots is not None:
            if not isinstance(spell_slots, list):
                raise TypeError("Sheet edit spell slots must be a list.")
            for entry in spell_slots:
                if not isinstance(entry, dict):
                    raise TypeError("Each sheet edit spell slot row must be an object.")
                if "delta_used" in entry:
                    raise ValueError("Sheet edit spell slots must use absolute used values, not delta actions.")
                if "level" not in entry:
                    raise ValueError("Each sheet edit spell slot row needs a level.")
                if "used" not in entry:
                    raise ValueError("Each sheet edit spell slot row needs a used value.")
                self._require_resource(
                    record, "spell_slot",
                    f"{normalize_spell_slot_lane_id(entry.get('slot_lane_id'))}:{int(entry.get('level'))}",
                )
                self._apply_spell_slots_update(
                    state,
                    int(entry.get("level")),
                    spellcasting=record.definition.spellcasting,
                    slot_lane_id=str(entry.get("slot_lane_id") or ""),
                    used=entry.get("used"),
                )
                applied_changes = True

        if inventory is not None:
            if not isinstance(inventory, list):
                raise TypeError("Sheet edit inventory must be a list.")
            for entry in inventory:
                if not isinstance(entry, dict):
                    raise TypeError("Each sheet edit inventory row must be an object.")
                item_id = str(entry.get("id") or "").strip()
                if not item_id:
                    raise ValueError("Each sheet edit inventory row needs an id.")
                if "delta" in entry:
                    raise ValueError("Sheet edit inventory must use absolute quantities, not delta actions.")
                if "quantity" not in entry:
                    raise ValueError(f"Sheet edit inventory row '{item_id}' is missing a quantity.")
                self._apply_inventory_quantity_update(
                    state,
                    item_id,
                    quantity=entry.get("quantity"),
                )
                applied_changes = True

        if currency is not None:
            if not isinstance(currency, dict):
                raise TypeError("Sheet edit currency must be an object.")
            if "delta" in currency:
                raise ValueError("Sheet edit currency must use absolute coin values, not delta actions.")
            if is_xianxia_system(record.definition.system) and any(
                key in currency for key in XIANXIA_CURRENCY_KEYS
            ):
                self._apply_xianxia_currency_update(state, values=currency)
                applied_changes = True
            elif any(key in currency for key in ("cp", "sp", "ep", "gp", "pp")):
                self._apply_currency_update(state, values=currency)
                applied_changes = True

        if notes is not None:
            if not isinstance(notes, dict):
                raise TypeError("Sheet edit notes must be an object.")
            if "player_notes_markdown" in notes:
                self._apply_player_notes_update(
                    state,
                    notes_markdown=str(notes.get("player_notes_markdown") or ""),
                )
                applied_changes = True

        if personal is not None:
            if not isinstance(personal, dict):
                raise TypeError("Sheet edit personal details must be an object.")
            personal_updates: dict[str, str] = {}
            if "physical_description_markdown" in personal:
                personal_updates["physical_description_markdown"] = str(
                    personal.get("physical_description_markdown") or ""
                )
            if "background_markdown" in personal:
                personal_updates["background_markdown"] = str(personal.get("background_markdown") or "")
            if personal_updates:
                self._apply_personal_details_update(state, **personal_updates)
                applied_changes = True

        if not applied_changes:
            raise ValueError("No Character-page sheet edits were provided.")

        state = self._apply_final_hp_transition(record, state)
        return self._replace_state(
            record,
            state,
            expected_revision=expected_revision,
            updated_by_user_id=updated_by_user_id,
        )

    def _apply_final_hp_transition(
        self, record: CharacterRecord, state: dict[str, Any]
    ) -> dict[str, Any]:
        # Explicit edits must finish first; the end cost belongs to the final HP state.
        if int(dict(state.get("vitals") or {}).get("current_hp") or 0) <= 0:
            active_form = str(divine_avatar_forms_state_from(state).get("active_form") or "")
            if active_form:
                # Check every explicit value before computing transition-owned costs.
                state = validate_state(
                    record.definition, state,
                    source_authority=self.current_authority(record),
                    previous_state=record.state_record.state,
                )
                return end_divine_avatar_form_automatically(
                    record.definition, state, active_form, reason="unconscious"
                )
        return state

    def _apply_vitals_update(
        self,
        state: dict[str, Any],
        *,
        current_hp: Any | None = None,
        temp_hp: Any | None = None,
        hp_delta: Any | None = None,
        temp_hp_delta: Any | None = None,
        clear_temp_hp: bool = False,
    ) -> None:
        vitals = dict(state.get("vitals") or {})
        next_current_hp = int(vitals.get("current_hp") or 0)
        next_temp_hp = int(vitals.get("temp_hp") or 0)

        if current_hp is not None and str(current_hp).strip() != "":
            next_current_hp = int(current_hp)
        if hp_delta is not None and str(hp_delta).strip() != "":
            next_current_hp += int(hp_delta)

        if clear_temp_hp:
            next_temp_hp = 0
        elif temp_hp is not None and str(temp_hp).strip() != "":
            next_temp_hp = int(temp_hp)
        if temp_hp_delta is not None and str(temp_hp_delta).strip() != "":
            next_temp_hp += int(temp_hp_delta)

        vitals["current_hp"] = next_current_hp
        vitals["temp_hp"] = next_temp_hp
        state["vitals"] = vitals

    def _apply_xianxia_stance_update(
        self,
        state: dict[str, Any],
        *,
        current_stance: Any | None = None,
        temp_stance: Any | None = None,
    ) -> None:
        if (
            (current_stance is None or str(current_stance).strip() == "")
            and (temp_stance is None or str(temp_stance).strip() == "")
        ):
            return

        xianxia_state = dict(state.get("xianxia") or {})
        vitals = dict(xianxia_state.get("vitals") or {})
        if current_stance is not None and str(current_stance).strip() != "":
            vitals["current_stance"] = int(current_stance)
        if temp_stance is not None and str(temp_stance).strip() != "":
            vitals["temp_stance"] = int(temp_stance)
        xianxia_state["vitals"] = vitals
        state["xianxia"] = xianxia_state

    def _apply_xianxia_energy_update(
        self,
        state: dict[str, Any],
        *,
        current_jing: Any | None = None,
        current_qi: Any | None = None,
        current_shen: Any | None = None,
    ) -> None:
        submitted = {
            "jing": current_jing,
            "qi": current_qi,
            "shen": current_shen,
        }
        if all(value is None or str(value).strip() == "" for value in submitted.values()):
            return

        xianxia_state = dict(state.get("xianxia") or {})
        energies = dict(xianxia_state.get("energies") or {})
        for key, value in submitted.items():
            if value is None or str(value).strip() == "":
                continue
            energy = dict(energies.get(key) or {})
            energy["current"] = int(value)
            energies[key] = energy
        xianxia_state["energies"] = energies
        state["xianxia"] = xianxia_state

    def _apply_xianxia_yin_yang_update(
        self,
        state: dict[str, Any],
        *,
        current_yin: Any | None = None,
        current_yang: Any | None = None,
    ) -> None:
        if (
            (current_yin is None or str(current_yin).strip() == "")
            and (current_yang is None or str(current_yang).strip() == "")
        ):
            return

        xianxia_state = dict(state.get("xianxia") or {})
        yin_yang = dict(xianxia_state.get("yin_yang") or {})
        if current_yin is not None and str(current_yin).strip() != "":
            yin_yang["yin_current"] = int(current_yin)
        if current_yang is not None and str(current_yang).strip() != "":
            yin_yang["yang_current"] = int(current_yang)
        xianxia_state["yin_yang"] = yin_yang
        state["xianxia"] = xianxia_state

    def _apply_xianxia_dao_update(
        self,
        state: dict[str, Any],
        *,
        current_dao: Any | None = None,
    ) -> None:
        if current_dao is None or str(current_dao).strip() == "":
            return

        xianxia_state = dict(state.get("xianxia") or {})
        dao = dict(xianxia_state.get("dao") or {})
        dao["current"] = int(current_dao)
        xianxia_state["dao"] = dao
        state["xianxia"] = xianxia_state

    def _apply_xianxia_active_state_update(
        self,
        state: dict[str, Any],
        *,
        active_stance_name: Any | None = None,
        active_aura_name: Any | None = None,
    ) -> None:
        if active_stance_name is None and active_aura_name is None:
            return

        xianxia_state = dict(state.get("xianxia") or {})
        if active_stance_name is not None:
            xianxia_state["active_stance"] = self._manual_active_state_record(
                active_stance_name
            )
        if active_aura_name is not None:
            xianxia_state["active_aura"] = self._manual_active_state_record(
                active_aura_name
            )
        state["xianxia"] = xianxia_state

    def _manual_active_state_record(self, value: Any) -> dict[str, str] | None:
        name = " ".join(str(value or "").split()).strip()
        return {"name": name} if name else None

    def _apply_resource_update(
        self,
        state: dict[str, Any],
        resource_id: str,
        *,
        current: Any | None = None,
        delta: Any | None = None,
    ) -> None:
        resource = self._find_by_id(state.get("resources") or [], resource_id, "resource")
        next_current = int(resource.get("current") or 0)
        if current is not None and str(current).strip() != "":
            next_current = int(current)
        if delta is not None and str(delta).strip() != "":
            next_current += int(delta)
        resource["current"] = next_current

    def _apply_spell_slots_update(
        self,
        state: dict[str, Any],
        level: int,
        *,
        spellcasting: dict[str, Any],
        slot_lane_id: str = "",
        used: Any | None = None,
        delta_used: Any | None = None,
    ) -> None:
        from .character_spell_slots import bind_class_slot_observations, spell_slot_lanes_from_spellcasting

        clean_lane_id = normalize_spell_slot_lane_id(slot_lane_id)
        lane_map, ambiguous_levels = bind_class_slot_observations(
            spell_slot_lanes_from_spellcasting(spellcasting), state.get("spell_slots"),
        )
        if int(level) in ambiguous_levels:
            raise ValueError("Spell-slot ownership needs repair before changing usage.")
        slot = lane_map.get((clean_lane_id, int(level)))
        if slot is None:
            lane_label = f" in slot lane '{clean_lane_id}'" if clean_lane_id else ""
            raise ValueError(f"Unknown spell slot level: {level}{lane_label}")
        if clean_lane_id:
            slot["slot_lane_id"] = clean_lane_id
        next_used = int(slot.get("used") or 0)
        if used is not None and str(used).strip() != "":
            next_used = int(used)
        if delta_used is not None and str(delta_used).strip() != "":
            next_used += int(delta_used)
        slot["used"] = next_used

    def _apply_inventory_quantity_update(
        self,
        state: dict[str, Any],
        item_id: str,
        *,
        quantity: Any | None = None,
        delta: Any | None = None,
    ) -> None:
        item = self._find_by_id(state.get("inventory") or [], item_id, "inventory item")
        next_quantity = int(item.get("quantity") or 0)
        if quantity is not None and str(quantity).strip() != "":
            next_quantity = int(quantity)
        if delta is not None and str(delta).strip() != "":
            next_quantity += int(delta)
        item["quantity"] = next_quantity

    def _require_xianxia_record(self, record: CharacterRecord) -> None:
        if not is_xianxia_system(record.definition.system):
            raise ValueError("Xianxia inventory operations require a Xianxia character.")

    def _normalize_feature_state_key(self, value: Any) -> str:
        normalized = self._coerce_text(value).replace("-", "_").replace(" ", "_").casefold()
        if normalized in {"arcane_armor", "arcanearmor"}:
            return "arcane_armor"
        raise ValueError("Choose a supported feature state to update.")

    def _record_has_feature(self, record: CharacterRecord, feature_name: str) -> bool:
        from .character_page_companion import blocks_page_companion_heuristics
        from .committed_publication import active
        activated = active()
        authority = self.current_authority(record) if activated else None
        target = self._coerce_text(feature_name).casefold()
        return any(
            self._coerce_text(feature.get("name")).casefold() == target
            for feature in list(record.definition.features or [])
            if isinstance(feature, dict) and (not activated or not blocks_page_companion_heuristics(feature))
            and (authority is None or authority.status_for(
                "feature", str(feature.get("id") or ""),
            ) == "VERIFIED")
        )

    def _coerce_text(self, value: Any) -> str:
        return " ".join(str(value or "").split()).strip()

    def _coerce_bool(self, value: Any) -> bool:
        if isinstance(value, bool):
            return value
        if isinstance(value, (int, float)):
            return bool(int(value))
        return self._coerce_text(value).casefold() in {
            "1",
            "true",
            "yes",
            "on",
            "equipped",
            "enabled",
            "used",
            "recorded",
        }

    def _coerce_tags(self, value: Any) -> list[str]:
        if value is None:
            return []
        raw_values: list[Any]
        if isinstance(value, list):
            raw_values = list(value)
        elif isinstance(value, tuple):
            raw_values = list(value)
        elif isinstance(value, str):
            raw_values = value.split(",")
        else:
            raw_values = [value]
        return [self._coerce_text(item) for item in raw_values if self._coerce_text(item)]

    def _normalize_xianxia_inventory_state_payload(self, state: dict[str, Any]) -> dict[str, Any]:
        xianxia_state = dict(state.get("xianxia") or {})
        raw_inventory = dict(xianxia_state.get("inventory") or {})
        raw_quantities = raw_inventory.get("quantities", raw_inventory.get("items", []))
        quantities = (
            [
                {"id": str(key), "quantity": value}
                for key, value in dict(raw_quantities).items()
            ]
            if isinstance(raw_quantities, dict)
            else list(raw_quantities)
        )
        if not isinstance(quantities, list):
            quantities = []
        normalized_quantities = self._coerce_xianxia_inventory_items(quantities)
        xianxia_state["inventory"] = {
            "enabled": bool(normalized_quantities),
            "quantities": normalized_quantities,
        }
        state["xianxia"] = xianxia_state
        self._sync_top_level_xianxia_inventory(state, normalized_quantities)
        return state

    def _coerce_xianxia_inventory_row(self, value: Any) -> dict[str, Any]:
        if not isinstance(value, dict):
            return {}
        payload = normalize_xianxia_inventory_row(value)
        if not payload:
            return {}
        quantity = int(payload.get("quantity") or 0)
        payload["quantity"] = quantity
        if "id" not in payload or not payload["id"]:
            return payload
        payload["id"] = self._coerce_text(payload["id"])
        return payload

    def _xianxia_inventory_rows(self, state: dict[str, Any]) -> list[dict[str, Any]]:
        xianxia_state = dict(state.get("xianxia") or {})
        raw_inventory = dict(xianxia_state.get("inventory") or {})
        return [self._coerce_xianxia_inventory_row(item) for item in list(raw_inventory.get("quantities") or [])]

    def _existing_inventory_ids(self, items: list[dict[str, Any]]) -> set[str]:
        return {self._coerce_text(item.get("id")) for item in items if self._coerce_text(item.get("id"))}

    def _derive_inventory_id(self, row: dict[str, Any], existing_ids: set[str]) -> str:
        item_type = self._coerce_text(row.get("item_type"))
        name = self._coerce_text(row.get("name") or row.get("label"))
        catalog_ref = self._coerce_text(row.get("catalog_ref"))
        base = slugify(f"{item_type} {name}" if name else item_type) or slugify(catalog_ref)
        if not base:
            base = "item"
        candidate = base
        if candidate not in existing_ids:
            return candidate
        counter = 2
        while True:
            suffixed = f"{base}-{counter}"
            if suffixed not in existing_ids:
                return suffixed
            counter += 1

    def _sync_top_level_xianxia_inventory(
        self,
        state: dict[str, Any],
        quantities: list[dict[str, Any]],
    ) -> None:
        xianxia_state = dict(state.get("xianxia") or {})
        xianxia_state["inventory"] = {
            "enabled": bool(quantities),
            "quantities": quantities,
        }
        state["xianxia"] = xianxia_state

        top_level_inventory: list[dict[str, Any]] = []
        for item in quantities:
            top_level_inventory.append(
                {
                    "id": item.get("id"),
                    "catalog_ref": item.get("catalog_ref"),
                    "name": item.get("name"),
                    "quantity": int(item.get("quantity") or 0),
                    "item_type": item.get("item_type"),
                    "item_nature": item.get("item_nature"),
                    "equippable": bool(item.get("equippable", False)),
                    "is_equipped": bool(item.get("is_equipped", False)),
                    "weight": item.get("weight"),
                    "is_attuned": bool(item.get("is_attuned", False)),
                    "charges_current": item.get("charges_current"),
                    "charges_max": item.get("charges_max"),
                    "notes": item.get("notes", ""),
                    "tags": list(item.get("tags") or []),
                    "legacy_tags": list(item.get("legacy_tags") or []),
                    "systems_ref": item.get("systems_ref"),
                }
            )
        state["inventory"] = top_level_inventory

    def _coerce_inventory_systems_ref(self, systems_ref: Any) -> dict[str, str] | None:
        if isinstance(systems_ref, dict):
            payload: dict[str, str] = {}
            for key, value in systems_ref.items():
                normalized_key = self._coerce_text(key)
                if not normalized_key:
                    continue
                normalized_value = self._coerce_text(value)
                if not normalized_value:
                    continue
                payload[normalized_key] = normalized_value
            return payload if payload else None
        if not isinstance(systems_ref, str):
            return None
        normalized = self._coerce_text(systems_ref)
        if not normalized:
            return None
        return {"slug": normalized}

    def _payload_to_xianxia_inventory_row(self, item: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(item, dict):
            return {}
        row = {
            "id": self._coerce_text(item.get("id")),
            "catalog_ref": self._coerce_text(item.get("catalog_ref")),
            "name": self._coerce_text(item.get("name") or item.get("label")),
            "quantity": int(item.get("quantity")) if item.get("quantity") not in (None, "") else 1,
            "notes": self._coerce_text(item.get("notes") or item.get("note")),
            "tags": self._coerce_tags(item.get("tags")),
            "item_type": self._coerce_text(item.get("item_type")),
            "item_nature": self._coerce_text(item.get("item_nature")),
            "equippable": item.get("equippable") if "equippable" in item else None,
            "is_equipped": item.get("is_equipped") if "is_equipped" in item else None,
            "systems_ref": None,
        }
        systems_ref = item.get("systems_ref")
        if isinstance(systems_ref, dict):
            row["systems_ref"] = self._coerce_inventory_systems_ref(systems_ref)
        elif isinstance(systems_ref, str):
            normalized = self._coerce_text(systems_ref)
            if normalized:
                row["systems_ref"] = {"slug": normalized}

        return {key: value for key, value in row.items() if value is not None and value != []}

    def _merge_xianxia_inventory_row(
        self,
        base_row: dict[str, Any],
        update: dict[str, Any],
    ) -> dict[str, Any]:
        merged: dict[str, Any] = dict(base_row)
        explicit_equippable = "equippable" in update
        if "item_type" in update and update["item_type"]:
            merged["item_type"] = update["item_type"]
        if "item_nature" in update:
            merged["item_nature"] = self._coerce_text(update.get("item_nature"))
        if "name" in update:
            merged["name"] = self._coerce_text(update.get("name"))
        if "quantity" in update:
            merged["quantity"] = int(update.get("quantity") or 0)
        if "notes" in update:
            merged["notes"] = self._coerce_text(update.get("notes"))
        if "tags" in update:
            merged["tags"] = self._coerce_tags(update.get("tags"))
        if "catalog_ref" in update:
            merged["catalog_ref"] = self._coerce_text(update.get("catalog_ref"))
        if "equippable" in update:
            merged["equippable"] = self._coerce_bool(update.get("equippable"))
        if "is_equipped" in update:
            merged["is_equipped"] = self._coerce_bool(update.get("is_equipped"))
        if "systems_ref" in update:
            systems_ref = update.get("systems_ref")
            merged["systems_ref"] = (
                self._coerce_inventory_systems_ref(systems_ref)
                if systems_ref is not None
                else None
            )
            if merged.get("systems_ref") is None:
                merged.pop("systems_ref", None)

        if not explicit_equippable:
            merged.pop("equippable", None)

        normalized = normalize_xianxia_inventory_row(merged)
        if not bool(normalized.get("equippable", False)):
            normalized["is_equipped"] = False

        return normalized

    def _apply_xianxia_inventory_add_item(self, state: dict[str, Any], item: dict[str, Any]) -> None:
        payload = self._payload_to_xianxia_inventory_row(item)
        if "name" not in payload and "catalog_ref" not in payload:
            raise ValueError("Inventory item requires a name.")
        if "quantity" not in payload:
            payload["quantity"] = 1

        quantities = self._xianxia_inventory_rows(state)
        existing_ids = self._existing_inventory_ids(quantities)
        if not payload.get("id"):
            payload["id"] = self._derive_inventory_id(payload, existing_ids)
        elif payload["id"] in existing_ids:
            raise ValueError(f"Duplicate inventory item id: {payload['id']}")
        normalized = self._coerce_xianxia_inventory_row(payload)
        if normalized.get("is_equipped") and not bool(normalized.get("equippable", False)):
            raise ValueError("Cannot equip non-equippable item.")

        quantities.append(normalized)
        self._sync_top_level_xianxia_inventory(state, self._coerce_xianxia_inventory_items(quantities))

    def _coerce_xianxia_inventory_items(self, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        normalized_items: list[dict[str, Any]] = []
        existing_ids: set[str] = set()
        for item in items:
            normalized = self._coerce_xianxia_inventory_row(item)
            if not normalized:
                continue
            row_id = self._coerce_text(normalized.get("id"))
            if row_id and row_id in existing_ids:
                normalized["id"] = self._derive_inventory_id(normalized, existing_ids)
            elif not row_id:
                normalized["id"] = self._derive_inventory_id(normalized, existing_ids)
            existing_ids.add(self._coerce_text(normalized["id"]))
            normalized_items.append(normalize_xianxia_inventory_row(normalized))
        return normalized_items

    def _apply_xianxia_inventory_remove_item(self, state: dict[str, Any], item_id: str) -> None:
        quantities = self._xianxia_inventory_rows(state)
        next_quantities = [item for item in quantities if item.get("id") != item_id]
        if len(next_quantities) == len(quantities):
            raise ValueError(f"Unknown Xianxia inventory item: {item_id}")
        self._sync_top_level_xianxia_inventory(
            state,
            self._coerce_xianxia_inventory_items(next_quantities),
        )

    def _apply_xianxia_inventory_edit_item(self, state: dict[str, Any], item_id: str, item: dict[str, Any]) -> None:
        quantities = self._xianxia_inventory_rows(state)
        for index, existing in enumerate(quantities):
            if existing.get("id") == item_id:
                payload = self._payload_to_xianxia_inventory_row(item)
                merged = self._merge_xianxia_inventory_row(existing, payload)
                merged["id"] = item_id
                quantities[index] = merged
                self._sync_top_level_xianxia_inventory(
                    state,
                    self._coerce_xianxia_inventory_items(quantities),
                )
                return
        raise ValueError(f"Unknown Xianxia inventory item: {item_id}")

    def _apply_xianxia_inventory_quantity_update(
        self,
        state: dict[str, Any],
        item_id: str,
        *,
        quantity: Any | None = None,
        delta: Any | None = None,
    ) -> None:
        quantities = self._xianxia_inventory_rows(state)
        for row in quantities:
            if row.get("id") == item_id:
                next_quantity = int(row.get("quantity") or 0)
                if quantity is not None and str(quantity).strip() != "":
                    next_quantity = int(quantity)
                if delta is not None and str(delta).strip() != "":
                    next_quantity += int(delta)
                row["quantity"] = next_quantity
                self._sync_top_level_xianxia_inventory(
                    state,
                    self._coerce_xianxia_inventory_items(quantities),
                )
                return
        raise ValueError(f"Unknown Xianxia inventory item: {item_id}")

    def _apply_xianxia_inventory_equipped_state(
        self,
        state: dict[str, Any],
        item_id: str,
        is_equipped: bool,
    ) -> None:
        quantities = self._xianxia_inventory_rows(state)
        for row in quantities:
            if row.get("id") == item_id:
                if is_equipped and not bool(row.get("equippable", False)):
                    raise ValueError("Cannot equip a non-equippable item.")
                row["is_equipped"] = bool(is_equipped)
                self._sync_top_level_xianxia_inventory(
                    state,
                    self._coerce_xianxia_inventory_items(quantities),
                )
                return
        raise ValueError(f"Unknown Xianxia inventory item: {item_id}")

    def _apply_currency_update(
        self,
        state: dict[str, Any],
        *,
        values: dict[str, Any],
    ) -> None:
        currency = dict(state.get("currency") or {})
        for key in DND_CURRENCY_KEYS:
            next_value = int(currency.get(key) or 0)
            raw_value = values.get(key)
            if raw_value is not None and str(raw_value).strip() != "":
                next_value = int(raw_value)
            currency[key] = next_value
        state["currency"] = currency

    def _apply_xianxia_currency_update(
        self,
        state: dict[str, Any],
        *,
        values: dict[str, Any],
    ) -> None:
        xianxia_state = dict(state.get("xianxia") or {})
        currency = dict(xianxia_state.get("currency") or {})
        for key in XIANXIA_CURRENCY_KEYS:
            next_value = int(currency.get(key) or 0)
            raw_value = values.get(key)
            if raw_value is not None and str(raw_value).strip() != "":
                next_value = int(raw_value)
            currency[key] = max(0, next_value)
        xianxia_state["currency"] = currency
        state["xianxia"] = xianxia_state

    def _apply_player_notes_update(
        self,
        state: dict[str, Any],
        *,
        notes_markdown: str,
    ) -> None:
        notes = dict(state.get("notes") or {})
        normalized_notes = sanitize_rich_markdown(notes_markdown)
        notes["player_notes_markdown"] = normalized_notes
        state["notes"] = notes

    def _apply_personal_details_update(
        self,
        state: dict[str, Any],
        *,
        physical_description_markdown: str | None = None,
        background_markdown: str | None = None,
    ) -> None:
        notes = dict(state.get("notes") or {})
        if physical_description_markdown is not None:
            notes["physical_description_markdown"] = sanitize_rich_markdown(
                physical_description_markdown
            )
        if background_markdown is not None:
            notes["background_markdown"] = sanitize_rich_markdown(background_markdown)
        state["notes"] = notes

    def preview_rest(self, record: CharacterRecord, rest_type: str) -> CharacterRestPreview:
        normalized_rest = self._normalize_rest_type(rest_type)
        authority = self._require_rest_authority(record, normalized_rest)
        return self._rest_preview_with_state(record, normalized_rest, authority)[0]

    def _rest_preview_with_state(self, record, normalized_rest, authority):
        """Native preview and its exact modeled state, sharing one evaluation."""
        state = record.state_record.state
        modeled_state, changes, skipped = self._evaluate_rest_transition(
            record.definition, state, normalized_rest, authority,
        )
        hit_die_inputs_available = bool(
            list(dict(state.get("hit_dice") or {}).get("pools") or [])
            and self._verified_hit_die_faces(record.definition, state, authority)
        )
        can_apply = bool(changes) or authority is None or bool(
            authority.field_status("stats.max_hp").is_effective or hit_die_inputs_available
        )
        return CharacterRestPreview(
            rest_type=normalized_rest,
            label=self._rest_label(normalized_rest),
            changes=changes,
            adjustments=self._rest_adjustments_from_state(
                modeled_state,
                record.definition,
                source_authority=authority,
            ),
            skipped=skipped,
            can_apply=can_apply,
        ), modeled_state

    def apply_rest(
        self,
        record: CharacterRecord,
        rest_type: str,
        *,
        expected_revision: int,
        current_hp: Any | None = None,
        hit_dice_current: dict[int, Any] | None = None,
        updated_by_user_id: int | None = None,
    ) -> CharacterStateRecord:
        normalized_rest = self._normalize_rest_type(rest_type)
        from .prepared_character_writes import try_write_rest
        prepared_result = try_write_rest(self, record, normalized_rest,
            expected_revision=expected_revision, current_hp=current_hp,
            hit_dice_current=hit_dice_current, updated_by_user_id=updated_by_user_id)
        if prepared_result is not None:
            return prepared_result
        authority = self._require_rest_authority(record, normalized_rest)
        if current_hp is not None:
            self._require_field(record, "stats.max_hp")
        if hit_dice_current:
            for faces in hit_dice_current:
                self._require_resource(record, "hit_die", str(faces))
        prior_state = record.state_record.state
        state, _, skipped = self._evaluate_rest_transition(
            record.definition, prior_state, normalized_rest, authority, describe=False,
        )

        if current_hp is not None and str(current_hp).strip() != "":
            self._apply_vitals_update(state, current_hp=current_hp)
        if hit_dice_current is not None and not is_xianxia_system(record.definition.system):
            state = (set_hit_dice_current_values(record.definition, state, hit_dice_current)
                     if authority is None else set_verified_hit_dice_current_values(
                         record.definition, state, hit_dice_current,
                         self._verified_hit_die_faces(record.definition, state, authority)))

        state = self._apply_final_hp_transition(record, state)
        if authority is not None and state == prior_state and skipped:
            raise ValueError("No verified recovery can be applied by this rest.")
        from .character_spell_slots import SLOT_GRANTS_KEY, slot_grant_intent
        intent = (slot_grant_intent(prior_state, state, {"kind": "long_rest"})
            if normalized_rest == "long" and prior_state.get(SLOT_GRANTS_KEY, []) != state.get(SLOT_GRANTS_KEY, []) else None)
        return self._replace_state(
            record,
            state,
            expected_revision=expected_revision,
            updated_by_user_id=updated_by_user_id,
            slot_grant_intent=intent,
        )

    @staticmethod
    def _qualified_item_hd_bonus(definition, authority):
        from .character_item_capabilities import qualified_hit_die_recovery_bonus
        return qualified_hit_die_recovery_bonus(authority, definition)

    def _rest_hit_dice_state(self, definition, state, authority):
        if authority is None:
            return apply_long_rest_hit_dice_recovery(definition, state)
        return recover_verified_hit_dice_pools(definition, state,
            self._verified_hit_die_faces(definition, state, authority),
            verified_total_level=self._verified_character_level(definition, authority),
            recovery_bonus=self._qualified_item_hd_bonus(definition, authority))

    def _rest_item_use_rows(self, definition, state, authority, rest_type):
        if authority is None:
            return []
        from .character_item_capabilities import known_counter
        result = []
        for item in state.get("inventory", []):
            if not isinstance(item, dict):
                continue
            rule = authority.item_counter_rule(definition, item.get("id"))
            if (rule is None or not known_counter(item, rule["maximum"])
                    or not authority.resource_status("item_charge", item.get("id")).is_effective
                    or not self._should_reset_resource(rule, rest_type)):
                continue
            result.append((item, rule))
        return result

    def _evaluate_rest_transition(self, definition, state, rest_type, authority, *, describe=True):
        # Recovery can replace retained values that have no numeric display.
        from .character_spell_slots import (
            SLOT_GRANTS_KEY, bind_class_slot_observations, expire_slot_grants,
            spell_slot_contributions, spell_slot_lanes_from_spellcasting,
        )

        spellcasting = definition.spellcasting
        xianxia = is_xianxia_system(definition.system)
        changes: list[CharacterRestChange] = []
        skipped: list[str] = []
        modeled = deepcopy(state)
        ambiguous_levels = set()
        if rest_type == "long":
            _, ambiguous_levels = bind_class_slot_observations(
                spell_slot_lanes_from_spellcasting(spellcasting), state.get("spell_slots"),
            )
            skipped.extend(f"Level {level} spell slots (NEEDS REPAIR)" for level in sorted(ambiguous_levels))
            if state.get(SLOT_GRANTS_KEY, []) != []:
                modeled = expire_slot_grants(modeled, authority)
                remaining = modeled.get(SLOT_GRANTS_KEY, [])
                removed_grants = describe and remaining != state.get(SLOT_GRANTS_KEY)
                remaining_ids = {pool["id"] for pool in remaining} if removed_grants else None
                grant_pools = [
                    pool for pool in spell_slot_contributions(spellcasting, state, authority)
                    if pool["source_kind"] != "class"
                ]
                for pool in grant_pools:
                    if remaining_ids is not None and pool["id"] not in remaining_ids and not pool["needs_repair"]:
                        maximum = sum(slot["max"] for slot in pool["slots"])
                        if maximum:
                            available = sum(slot["available"] for slot in pool["slots"])
                            changes.append(CharacterRestChange(
                                label=f"{pool['title']} slot capacity expires",
                                from_value=f"{available} available / {maximum}", to_value="0 available / 0",
                            ))
            else:
                grant_pools = []

        for resource in modeled.get("resources") or []:
            status = authority.resource_status("resource", str(resource.get("id") or "")) if authority is not None else None
            label = str(resource.get("label") or "Resource")
            if status is not None and not status.is_effective:
                if self._should_reset_resource(resource, rest_type):
                    skipped.append(f"{label} (NEEDS REPAIR)")
                continue
            effective = {**resource, **dict(status.effective or {})} if status is not None else resource
            if self._should_reset_resource(effective, rest_type):
                before = int(resource.get("current") or 0)
                after = self._reset_resource_value(effective)
                resource["current"] = after
                if describe and before != after:
                    maximum = effective.get("max")
                    changes.append(CharacterRestChange(
                        label=label,
                        from_value=self._resource_value_text(before, maximum),
                        to_value=self._resource_value_text(after, maximum),
                    ))

        for item, rule in self._rest_item_use_rows(definition, modeled, authority, rest_type):
            before, maximum = item["charges_current"], rule["maximum"]
            item["charges_current"] = maximum
            if describe and before != maximum:
                changes.append(CharacterRestChange(
                    label=f"{rule['name']} uses",
                    from_value=f"{before} / {maximum}", to_value=f"{maximum} / {maximum}",
                ))

        if rest_type == "long":
            if xianxia:
                if describe:
                    changes.extend(self._collect_xianxia_one_day_rest_changes(modeled, definition))
                self._apply_xianxia_one_day_rest(modeled, definition)
            else:
                modeled = self._rest_hit_dice_state(definition, modeled, authority)
                if describe and authority is None:
                    changes.extend(CharacterRestChange(**change) for change in hit_dice_rest_changes(definition, state, modeled))
                if authority is not None:
                    verified_faces = self._verified_hit_die_faces(definition, state, authority)
                if describe and authority is not None:
                    before_pools = {pool.get("faces"): pool for pool in dict(state.get("hit_dice") or {}).get("pools") or []
                                    if isinstance(pool, dict)}
                    for pool in dict(modeled.get("hit_dice") or {}).get("pools") or []:
                        if not isinstance(pool, dict) or pool.get("faces") not in verified_faces:
                            continue
                        prior = before_pools.get(pool["faces"])
                        if prior is not None and prior.get("current") != pool.get("current"):
                            changes.append(CharacterRestChange(
                                label=f"Hit Dice d{pool['faces']}",
                                from_value=f"{prior.get('current', 0)}/{prior.get('max', 0)}",
                                to_value=f"{pool.get('current', 0)}/{pool.get('max', 0)}",
                            ))
            lane_titles = spell_slot_lane_title_map(spellcasting) if describe else {}
            for slot in modeled.get("spell_slots") or []:
                level = int(slot.get("level") or 0)
                if level in ambiguous_levels:
                    continue
                lane_id = normalize_spell_slot_lane_id(slot.get("slot_lane_id"))
                if authority is not None and not authority.resource_status("spell_slot", f"{lane_id}:{level}").is_effective:
                    skipped.append(f"Level {level} spell slots (NEEDS REPAIR)")
                    continue
                prior_used = slot.get("used")
                slot["used"] = 0
                if not describe:
                    continue
                try:
                    used = int(prior_used or 0)
                    maximum = int(slot.get("max") or 0)
                except (TypeError, ValueError, OverflowError):
                    # There is no numeric before-value to show for this reset.
                    continue
                if used > 0:
                    label = f"{self._spell_level_label(level)} spell slots"
                    if len(lane_titles) > 1:
                        lane_title = str(lane_titles.get(lane_id) or "Spell slots").strip()
                        label = f"{lane_title}: {label}"
                    changes.append(CharacterRestChange(
                        label=label, from_value=f"{maximum - used} available / {maximum}",
                        to_value=f"{maximum} available / {maximum}",
                    ))
            if authority is not None:
                skipped.extend(f"{pool['title']} (NEEDS REPAIR; capacity preserved)"
                               for pool in grant_pools if pool.get("needs_repair"))
                if xianxia:
                    verified_faces = self._verified_hit_die_faces(definition, state, authority)
                skipped.extend(f"Hit Dice d{pool.get('faces')} (NEEDS REPAIR)"
                               for pool in dict(state.get("hit_dice") or {}).get("pools") or []
                               if isinstance(pool, dict) and pool.get("faces") not in verified_faces)
        elif authority is None and not xianxia:
            modeled = normalize_hit_dice_state_payload(definition, modeled)

        if authority is not None:
            for entry in authority.item_capability_entries(definition):
                counter = entry["capability"].get("counter")
                if counter is not None and self._should_reset_resource(counter, rest_type) and not authority.resource_status(
                        "item_charge", entry["physical_id"]).is_effective:
                    skipped.append(f"{entry['name']} uses (current availability unrecorded or incompatible)")
            if not authority.field_status("stats.max_hp").is_effective:
                skipped.append("HP adjustment unavailable (NEEDS REPAIR)")
        return modeled, changes, skipped

    @staticmethod
    def _verified_hit_die_faces(definition: Any, state: dict[str, Any], authority: Any | None) -> set[int]:
        if authority is None:
            return {int(pool["faces"]) for pool in derive_hit_dice_max_pools(definition)}
        existing = list(dict(state.get("hit_dice") or {}).get("pools") or [])
        derived = derive_hit_dice_max_pools(definition)
        return {
            int(pool["faces"]) for pool in [*existing, *derived]
            if isinstance(pool, dict) and type(pool.get("faces")) is int
            and authority.resource_status("hit_die", str(pool["faces"])).is_effective
        }

    @staticmethod
    def _verified_character_level(definition: Any, authority: Any | None) -> int:
        rows = profile_class_rows(definition.profile)
        verified = (set(authority.verified_class_rows) if authority is not None
                    else {str(row.get("row_id") or "") for row in rows})
        return sum(row["level"] for row in rows
                   if str(row.get("row_id") or "") in verified
                   and type(row.get("level")) is int and row["level"] > 0)

    @classmethod
    def _hit_dice_authorized(cls, definition: Any, state: dict[str, Any], authority: Any | None) -> bool:
        if authority is None:
            return True
        existing = list(dict(state.get("hit_dice") or {}).get("pools") or [])
        derived = derive_hit_dice_max_pools(definition)
        verified = cls._verified_hit_die_faces(definition, state, authority)
        return all(
            isinstance(pool, dict) and pool.get("faces") in verified
            for pool in [*existing, *derived]
        )

    def _require_rest_authority(self, record: CharacterRecord, rest_type: str) -> Any | None:
        return self.current_authority(record)

    def _rest_adjustments_from_state(
        self,
        state: dict[str, Any],
        definition: Any,
        *, source_authority: Any | None = None,
    ) -> dict[str, Any]:
        vitals = dict(state.get("vitals") or {})
        adjustments: dict[str, Any] = {
            "current_hp": int(vitals.get("current_hp") or 0),
        }
        verified_faces = self._verified_hit_die_faces(definition, state, source_authority)
        if source_authority is None:
            hit_dice = hit_dice_summary_from_state(definition, state)
        else:
            pools = [dict(pool) for pool in list(dict(state.get("hit_dice") or {}).get("pools") or [])
                     if isinstance(pool, dict) and pool.get("faces") in verified_faces]
            pools.sort(key=lambda pool: int(pool["faces"]))
            total = self._verified_character_level(definition, source_authority)
            hit_dice = {
                "pools": [{**pool, "label": f"d{pool['faces']}",
                           "input_name": f"hit_dice_d{pool['faces']}"} for pool in pools],
                "value": " | ".join(f"d{pool['faces']} {pool.get('current', 0)}/{pool.get('max', 0)}" for pool in pools) or "--",
                "full_value": " + ".join(f"{pool.get('max', 0)}d{pool['faces']}" for pool in pools) or "--",
                "regain_on_long_rest": (max(1, total // 2) + self._qualified_item_hd_bonus(definition, source_authority)) if total else 0,
            }
        if list(hit_dice.get("pools") or []):
            adjustments["hit_dice"] = hit_dice
        from .character_spell_slots import spell_slot_contributions, spell_slot_totals
        contributions = spell_slot_contributions(definition.spellcasting, state, source_authority)
        adjustments["slot_pools"] = contributions
        adjustments["slot_totals"] = spell_slot_totals(contributions)
        return adjustments

    def _replace_state(
        self,
        record: CharacterRecord,
        state: dict[str, Any],
        *,
        expected_revision: int,
        updated_by_user_id: int | None = None,
        commit: bool = True,
        initial_item_charge_id: str | None = None,
        slot_grant_intent: Any | None = None,
        item_spell_intent: Any | None = None,
        item_action_intent: Any | None = None,
        prepared_item_intent: Any | None = None,
        assignment_intent: Any | None = None,
    ) -> CharacterStateRecord:
        from .committed_publication import active
        activated = active()
        if activated and not source_writer_reserved(self.state_store_connection()):
            raise CharacterStateConflictError("Character source writer reservation is unavailable.")
        if item_action_intent is not None and any(value is not None for value in (
                item_spell_intent, slot_grant_intent, initial_item_charge_id, prepared_item_intent)):
            raise ValueError("A noncasting item use cannot combine other state action or admission intents.")
        if prepared_item_intent is not None and any(value is not None for value in (
                item_spell_intent, slot_grant_intent, initial_item_charge_id, item_action_intent)):
            raise ValueError("Prepared ammunition owns one exact slot/load transition.")
        if assignment_intent is not None and (not activated
                or type(updated_by_user_id) is not int or updated_by_user_id < 1
                or assignment_intent.actor_id != updated_by_user_id
                or any(value is not None for value in (item_spell_intent, slot_grant_intent,
                    initial_item_charge_id, item_action_intent, prepared_item_intent))):
            raise ValueError("An assignment action owns one authenticated, exclusive ledger transition.")
        from .character_request_context import _consume_checked_hp_authority, recheck_state_action_authority
        authority = _consume_checked_hp_authority(self, record, state)
        if authority is None:
            authority = self.current_authority(record)
        spell_params = None
        if item_spell_intent is not None:
            import json
            spell_params = json.loads(item_spell_intent.params_json)
        external_observation = spell_params is not None and spell_params["kind"] == "observe_external"
        if external_observation:
            authority = self._bind_external_spell_observation(record, authority, spell_params)
        if authority is not None:
            # Validate before the CAS, then re-read current source policy and
            # audit witnesses immediately before the write boundary.
            validate_state(
                record.definition, state, source_authority=authority,
                previous_state=record.state_record.state,
                initial_item_charge_id=initial_item_charge_id,
            )
            if external_observation or not recheck_state_action_authority(self, record, state, authority):
                refreshed = self.current_authority(record)
                if external_observation:
                    refreshed = self._bind_external_spell_observation(record, refreshed, spell_params)
                if refreshed.identity != authority.identity:
                    raise CharacterStateConflictError("Character source authority changed before saving.")
        write_kwargs: dict[str, Any] = {
            "expected_revision": expected_revision,
            "updated_by_user_id": updated_by_user_id,
            "source_authority": authority,
            "previous_state": record.state_record.state,
        }
        if initial_item_charge_id is not None:
            write_kwargs["initial_item_charge_id"] = initial_item_charge_id
        if slot_grant_intent is not None:
            from .character_spell_slots import validate_slot_grant_transition
            validate_slot_grant_transition(record.state_record.state, state, record.definition, authority, slot_grant_intent)
            if type(updated_by_user_id) is not int or updated_by_user_id < 1 or not activated:
                raise ValueError("A source-owned slot action requires its authenticated actor and transaction.")
            write_kwargs["slot_grant_intent"] = slot_grant_intent
        if item_spell_intent is not None:
            from .character_item_casting import validate_transition
            validate_transition(record.state_record.state, state, record.definition, authority, item_spell_intent)
            if type(updated_by_user_id) is not int or updated_by_user_id < 1 or not activated:
                raise ValueError("An item spell action requires its authenticated actor and transaction.")
            write_kwargs["item_spell_intent"] = item_spell_intent
        if item_action_intent is not None:
            from .character_item_actions import validate_transition
            validate_transition(record.state_record.state, state, record.definition, authority, item_action_intent)
            if type(updated_by_user_id) is not int or updated_by_user_id < 1 or not activated:
                raise ValueError("A noncasting item action requires its authenticated actor and transaction.")
            write_kwargs["item_action_intent"] = item_action_intent
        from .character_item_prepared import validate_transition as validate_prepared
        validate_prepared(record.state_record.state, state, record.definition, authority, prepared_item_intent)
        if prepared_item_intent is not None:
            if type(updated_by_user_id) is not int or updated_by_user_id < 1 or not activated:
                raise ValueError("Prepared ammunition requires its authenticated actor and transaction.")
            write_kwargs["prepared_item_intent"] = prepared_item_intent
        from .character_artificer_assignments import validate_transition as validate_assignments
        validate_assignments(record.state_record.state, state, record.definition, authority, assignment_intent)
        if assignment_intent is not None:
            write_kwargs["assignment_intent"] = assignment_intent
        if not commit or activated:
            write_kwargs["commit"] = False
        from .character_request_context import before_state_observation_write
        before_state_observation_write(self)
        result = self.state_store.replace_state(record.definition, state, **write_kwargs)
        if assignment_intent is not None:
            import json
            from flask import current_app
            from .character_artificer_assignments import EVENT, audit_metadata
            metadata = audit_metadata(record.state_record.state, result.state, record.definition,
                authority, assignment_intent, expected_revision, result.revision)
            audit = current_app.extensions["auth_store"]
            if audit.sanitize_audit_metadata(metadata) != metadata or len(json.dumps(metadata).encode("utf-8")) > 65536:
                raise ValueError("The complete assignment observation does not fit its audit contract.")
            audit.insert_audit_event(event_type=EVENT, actor_user_id=updated_by_user_id,
                campaign_slug=record.definition.campaign_slug, character_slug=record.definition.character_slug,
                metadata=metadata, commit=False)
        if prepared_item_intent is not None:
            import json
            from flask import current_app
            from .character_item_prepared import EVENT, audit_metadata
            metadata = audit_metadata(record.state_record.state, result.state, record.definition, authority,
                prepared_item_intent, expected_revision, result.revision)
            audit = current_app.extensions["auth_store"]
            if audit.sanitize_audit_metadata(metadata) != metadata or len(json.dumps(metadata).encode("utf-8")) > 65536:
                raise ValueError("The complete prepared-ammunition action does not fit its audit contract.")
            audit.insert_audit_event(event_type=EVENT, actor_user_id=updated_by_user_id,
                campaign_slug=record.definition.campaign_slug, character_slug=record.definition.character_slug,
                metadata=metadata, commit=False)
        if item_action_intent is not None:
            import json
            from flask import current_app
            from .character_item_actions import EVENT, audit_metadata
            metadata = audit_metadata(record.state_record.state, result.state, record.definition, authority,
                item_action_intent, expected_revision, result.revision)
            audit = current_app.extensions["auth_store"]
            if audit.sanitize_audit_metadata(metadata) != metadata or len(json.dumps(metadata).encode("utf-8")) > 65536:
                raise ValueError("The complete noncasting item action does not fit its audit contract.")
            audit.insert_audit_event(event_type=EVENT, actor_user_id=updated_by_user_id,
                campaign_slug=record.definition.campaign_slug, character_slug=record.definition.character_slug,
                metadata=metadata, commit=False)
        if item_spell_intent is not None:
            import json
            from flask import current_app
            from .character_item_casting import validate_transition
            from .character_item_storage import EVENT, audit_metadata
            validate_transition(record.state_record.state, result.state, record.definition, authority, item_spell_intent)
            metadata = audit_metadata(record.state_record.state, result.state, record.definition, authority,
                spell_params, expected_revision)
            audit = current_app.extensions["auth_store"]
            if audit.sanitize_audit_metadata(metadata) != metadata or len(json.dumps(metadata).encode("utf-8")) > 65536:
                raise ValueError("The complete item spell action does not fit its audit contract.")
            audit.insert_audit_event(event_type=EVENT, actor_user_id=updated_by_user_id,
                campaign_slug=record.definition.campaign_slug, character_slug=record.definition.character_slug,
                metadata=metadata, commit=False)
        if slot_grant_intent is not None:
            import json
            from flask import current_app
            from .character_spell_slots import require_slot_grants_preserved, slot_value_digest
            require_slot_grants_preserved(state, result.state)
            if slot_value_digest(result.state) != slot_grant_intent.after_digest:
                raise ValueError("Slot action validation changed unrelated state; refresh before acting.")
            params = json.loads(slot_grant_intent.params_json)
            metadata = {"source": "spell_slot_contributions_v1", **params,
                "prior_state_revision": expected_revision, "state_revision": result.revision,
                "prior_state_digest": slot_value_digest(record.state_record.state),
                "state_digest": slot_value_digest(result.state)}
            audit = current_app.extensions["auth_store"]
            if audit.sanitize_audit_metadata(metadata) != metadata or len(json.dumps(metadata).encode("utf-8")) > 65536:
                raise ValueError("The complete slot action does not fit its audit contract.")
            audit.insert_audit_event(event_type="character_spell_slot_contribution_applied",
                actor_user_id=updated_by_user_id, campaign_slug=record.definition.campaign_slug,
                character_slug=record.definition.character_slug, metadata=metadata, commit=False)
        return result

    @staticmethod
    def state_store_connection():
        from .db import get_db
        return get_db()

    def _apply_xianxia_one_day_rest(self, state: dict[str, Any], definition: Any) -> None:
        xianxia_state = dict(state.get("xianxia") or {})
        vitals = dict(xianxia_state.get("vitals") or {})
        hp_max = xianxia_hp_max(definition)
        stance_max = xianxia_stance_max(definition)
        vitals["current_hp"] = hp_max
        vitals["current_stance"] = stance_max
        xianxia_state["vitals"] = vitals

        energies = {
            key: {"current": xianxia_energy_max(definition, key)}
            for key in XIANXIA_ENERGY_KEYS
        }
        xianxia_state["energies"] = energies
        xianxia_state["yin_yang"] = {
            "yin_current": xianxia_yin_max(definition),
            "yang_current": xianxia_yang_max(definition),
        }
        state["xianxia"] = xianxia_state

        shared_vitals = dict(state.get("vitals") or {})
        shared_vitals["current_hp"] = hp_max
        state["vitals"] = shared_vitals

    def _collect_xianxia_one_day_rest_changes(
        self,
        state: dict[str, Any],
        definition: Any,
    ) -> list[CharacterRestChange]:
        changes: list[CharacterRestChange] = []
        xianxia_state = dict(state.get("xianxia") or {})
        vitals = dict(xianxia_state.get("vitals") or {})
        self._append_pool_recovery_change(
            changes,
            label="HP",
            current=vitals.get("current_hp"),
            maximum=xianxia_hp_max(definition),
        )
        self._append_pool_recovery_change(
            changes,
            label="Stance",
            current=vitals.get("current_stance"),
            maximum=xianxia_stance_max(definition),
        )

        energies = dict(xianxia_state.get("energies") or {})
        for key in XIANXIA_ENERGY_KEYS:
            energy = dict(energies.get(key) or {})
            self._append_pool_recovery_change(
                changes,
                label=f"{_XIANXIA_ENERGY_LABELS[key]} Energy",
                current=energy.get("current"),
                maximum=xianxia_energy_max(definition, key),
            )

        yin_yang = dict(xianxia_state.get("yin_yang") or {})
        self._append_pool_recovery_change(
            changes,
            label="Yin",
            current=yin_yang.get("yin_current"),
            maximum=xianxia_yin_max(definition),
        )
        self._append_pool_recovery_change(
            changes,
            label="Yang",
            current=yin_yang.get("yang_current"),
            maximum=xianxia_yang_max(definition),
        )
        return changes

    def _append_pool_recovery_change(
        self,
        changes: list[CharacterRestChange],
        *,
        label: str,
        current: Any,
        maximum: int,
    ) -> None:
        current_value = max(0, int(current or 0))
        max_value = max(0, int(maximum))
        if current_value == max_value:
            return
        changes.append(
            CharacterRestChange(
                label=label,
                from_value=self._resource_value_text(current_value, max_value),
                to_value=self._resource_value_text(max_value, max_value),
            )
        )

    def _should_reset_resource(self, resource: dict[str, Any], rest_type: str) -> bool:
        reset_on = str(resource.get("reset_on") or "manual").strip().lower()
        rest_behavior = str(resource.get("rest_behavior") or "").strip().lower()
        if rest_behavior == "manual_only":
            return False
        if rest_type == "short":
            return reset_on == "short_rest"
        return reset_on in {"short_rest", "long_rest"}

    def _reset_resource_value(self, resource: dict[str, Any]) -> int:
        reset_to = str(resource.get("reset_to") or "unchanged").strip().lower()
        current = int(resource.get("current") or 0)
        max_value = resource.get("max")
        if reset_to == "unchanged":
            return current
        if reset_to == "max":
            if max_value is None:
                return current
            return int(max_value)
        if reset_to in {"zero", "0"}:
            return 0
        return int(reset_to)

    def _normalize_rest_type(self, rest_type: str) -> str:
        normalized = rest_type.strip().lower()
        if normalized not in {"short", "long"}:
            raise ValueError(f"Unsupported rest type: {rest_type}")
        return normalized

    def _rest_label(self, rest_type: str) -> str:
        return "Short Rest" if rest_type == "short" else "Long Rest"

    def _resource_value_text(self, current: int, max_value: Any | None) -> str:
        if max_value is None:
            return str(current)
        return f"{current} / {int(max_value)}"

    def _spell_level_label(self, level: int) -> str:
        if level == 1:
            return "1st level"
        if level == 2:
            return "2nd level"
        if level == 3:
            return "3rd level"
        return f"{level}th level"

    def _find_by_id(self, items: list[dict[str, Any]], target_id: str, item_type: str) -> dict[str, Any]:
        match = next((item for item in items if str(item.get("id") or "") == target_id), None)
        if match is None:
            raise ValueError(f"Unknown {item_type}: {target_id}")
        return match


_RESOURCE_AUTHORITY_METHODS = tuple(
    (name, getattr(CharacterStateService, name), getattr(CharacterStateService, name).__code__)
    for name in ("current_authority", "_require_resource")
)


def _committed_state_action(method):
    routine_action = method.__name__ in {
        "update_vitals", "update_currency", "update_player_notes", "update_spell_slots"}
    normalization = method.__name__ == "normalize_legacy_state"
    # Stale counters must not reconstruct Character authority before rejection.
    # Keep fresh-resource observation/reuse separate from this early guard.
    early_revision_action = routine_action or normalization or method.__name__ in {"update_resource", "apply_rest"}
    method_signature = signature(method) if early_revision_action else None

    @wraps(method)
    def wrapped(self, record: CharacterRecord, *args, **kwargs):
        from .committed_publication import active
        from .system_policy import require_character_mechanics_write

        require_character_mechanics_write(record.definition.system)
        if not active():
            if method.__name__ in {"update_vitals", "update_divine_avatar_form"} and kwargs.get("refresh_live_views"):
                with source_write_transaction(campaign_slug=record.definition.campaign_slug):
                    return method(self, record, *args, **kwargs)
            return method(self, record, *args, **kwargs)
        from .committed_character_publication import load_for_write
        from .db import get_db
        if normalization and kwargs.get("apply") is False:
            from .character_state_normalization import is_read_only_normalization_preview
            if is_read_only_normalization_preview(get_db()):
                return method(self, record, *args, **kwargs)
        owns_reservation = not get_db().in_transaction
        native_notes_invocation = False
        recheck_notes = False
        native_vitals_invocation = False
        native_resource_invocation = False
        native_resource_id = None
        native_inventory_quantity_invocation = False
        native_inventory_receipt_invocation = False
        native_inventory_item_id = None
        native_inventory_quantity = None
        with source_write_transaction(campaign_slug=record.definition.campaign_slug):
            current = load_for_write(
                SimpleNamespace(state_store=self.state_store),
                record.definition.campaign_slug, record.definition.character_slug,
            )
            if (current is None
                    or current.committed_revision != record.committed_revision
                    or current.definition.to_dict() != record.definition.to_dict()
                    or current.state_record.revision != record.state_record.revision
                    or current.state_record.state != record.state_record.state):
                raise CharacterStateConflictError(
                    "Character source or state changed before the requested action."
                )
            native_routine = (routine_action and type(self) is CharacterStateService
                              and is_dnd_5e_system(current.definition.system))
            native_avatar = (method.__name__ == "update_divine_avatar_form"
                             and type(self) is CharacterStateService
                             and is_dnd_5e_system(current.definition.system))
            native_revision_check = (early_revision_action and type(self) is CharacterStateService
                                     and is_dnd_5e_system(current.definition.system))
            expected = kwargs.get("expected_revision")
            if (native_revision_check and type(expected) is int and expected > 0
                    and expected != current.state_record.revision):
                try:
                    method_signature.bind(self, current, *args, **kwargs)
                except TypeError:
                    # Preserve Python argument errors without entering the body.
                    return method(self, current, *args, **kwargs)
                raise CharacterStateConflictError("Character state changed before the requested action.")
            from .character_request_context import ordinary_state_action_observation
            if owns_reservation and native_routine and method.__name__ == "update_player_notes":
                from flask import has_request_context, request
                if has_request_context():
                    from .prepared_character_writes import _native_policies, _native_notes_policies
                    native_notes_invocation = _native_policies(self) and _native_notes_policies(self)
                    recheck_notes = native_notes_invocation and request.endpoint == "character_session_notes"
            if owns_reservation and native_routine and method.__name__ == "update_vitals":
                from flask import has_request_context, request
                absolute_values = (kwargs.get("current_hp"), kwargs.get("temp_hp"))
                if (kwargs.get("refresh_live_views") is True
                        and has_request_context() and request.endpoint == "character_session_vitals"
                        and current.definition.system == "DND-5E" and current.definition.status == "active"
                        and not args and kwargs.get("commit", True) is True
                        and kwargs.get("clear_temp_hp", False) is False
                        and type(expected) is int and expected > 0
                        and type(kwargs.get("updated_by_user_id")) is int
                        and kwargs["updated_by_user_id"] > 0
                        and sum(value is not None for value in absolute_values) == 1
                        and all(type(value) in (type(None), int, str)
                                and (type(value) is not str or value.strip()) for value in absolute_values)
                        and all(kwargs.get(name) is None for name in (
                            "hp_delta", "temp_hp_delta", "hit_dice_current", "current_stance", "temp_stance",
                            "current_jing", "current_qi", "current_shen", "current_yin", "current_yang", "current_dao"))
                        and type(current.state_record.state) is dict
                        and type(current.state_record.state.get("vitals")) is dict
                        and type(current.state_record.state["vitals"].get("current_hp")) is int
                        and current.state_record.state["vitals"]["current_hp"] > 0):
                    from .prepared_character_writes import _native_policies
                    native_vitals_invocation = _native_policies(self)
            if (owns_reservation and method.__name__ == "update_resource"
                    and type(self) is CharacterStateService):
                from flask import has_request_context, request
                resource_id = args[0] if len(args) == 1 else None
                rows = (current.state_record.state.get("resources")
                        if type(current.state_record.state) is dict else None)
                matches = ([row for row in rows if type(row) is dict and row.get("id") == resource_id]
                           if type(rows) is list else [])
                if (has_request_context() and request.endpoint == "character_session_resource"
                        and current.definition.system == "DND-5E" and current.definition.status == "active"
                        and type(resource_id) is str and resource_id and resource_id == resource_id.strip()
                        and type(request.view_args) is dict
                        and request.view_args.get("resource_id") == resource_id
                        and type(expected) is int and expected > 0
                        and type(kwargs.get("updated_by_user_id")) is int
                        and kwargs["updated_by_user_id"] > 0
                        and type(kwargs.get("current")) in (int, str)
                        and str(kwargs["current"]).strip() and kwargs.get("delta") is None
                        and len(matches) == 1 and type(matches[0].get("max")) is int and matches[0]["max"] > 0
                        and type(matches[0].get("current")) is int
                        and 0 <= matches[0]["current"] <= matches[0]["max"]):
                    from .prepared_character_writes import _native_policies
                    native_resource_invocation = _native_policies(self)
                    native_resource_id = resource_id
            if (owns_reservation and method.__name__ == "update_inventory_quantity"
                    and type(self) is CharacterStateService):
                from flask import g, has_request_context, request
                if has_request_context():
                    from .auth_store import SessionRecord, UserAccount
                    user = getattr(g, "current_user", None)
                    session = getattr(g, "current_session_record", None)
                    item_id = args[0] if len(args) == 1 else None
                    rows = (current.state_record.state.get("inventory")
                            if type(current.state_record.state) is dict else None)
                    matches = ([row for row in rows if type(row) is dict and row.get("id") == item_id]
                               if type(rows) is list else [])
                    if (request.method == "POST" and request.endpoint == "character_session_inventory"
                            and request.form.get("page") == "inventory"
                            and ((request.form.get("mode") == "session"
                                  and request.form.get("return_view") == "session-character")
                                 or (request.form.get("mode") == "read"
                                     and request.form.get("return_view") in (None, "")))
                            and request.form.get("operation") in (None, "", "quantity")
                            and current.definition.system == "DND-5E" and current.definition.status == "active"
                            and type(request.view_args) is dict
                            and request.view_args.get("campaign_slug") == current.definition.campaign_slug
                            and request.view_args.get("character_slug") == current.definition.character_slug
                            and type(item_id) is str and item_id and item_id == item_id.strip()
                            and request.view_args.get("item_id") == item_id
                            and set(kwargs) <= {"expected_revision", "quantity", "delta", "updated_by_user_id"}
                            and type(expected) is int and expected > 0
                            and type(kwargs.get("updated_by_user_id")) is int
                            and kwargs["updated_by_user_id"] > 0
                            and type(user) is UserAccount and type(user.id) is int
                            and user.id == kwargs["updated_by_user_id"]
                            and getattr(g, "authenticated_user", None) is user
                            and getattr(g, "current_auth_source", None) == "browser_session"
                            and getattr(g, "current_api_token_record", None) is None
                            and type(session) is SessionRecord and session.user_id == user.id
                            and type(kwargs.get("quantity")) in (int, str)
                            and str(kwargs["quantity"]).strip() and kwargs.get("delta") is None
                            and len(matches) == 1 and type(matches[0].get("quantity")) is int
                            and matches[0]["quantity"] >= 0):
                        from .prepared_character_writes import (_native_policies,
                            _native_inventory_quantity_policies)
                        native_inventory_quantity_invocation = (
                            _native_policies(self) and _native_inventory_quantity_policies(self))
                        if (native_inventory_quantity_invocation
                                and expected != current.state_record.revision):
                            # A stale negative decision needs no numeric authority.
                            # Preserve the native body/error path for invalid input.
                            try:
                                valid_quantity = int(kwargs["quantity"]) >= 0
                            except (TypeError, ValueError):
                                valid_quantity = False
                            if valid_quantity:
                                raise CharacterStateConflictError(
                                    "Character state changed before the requested action.")
                            native_inventory_quantity_invocation = False
                        # Receipt admission only narrows the already-proved native
                        # invocation. It never changes write/validation/error order.
                        if (native_inventory_quantity_invocation
                                and request.headers.get("X-Character-Save-Ack") == "inventory-v1"
                                and not request.args
                                and request.form.get("mode") == "read"
                                and request.form.get("return_view") in (None, "")
                                and {"_csrf_token", "expected_revision", "mode", "page", "quantity"} <= set(request.form)
                                and set(request.form) <= {"_csrf_token", "expected_revision", "mode", "page",
                                                        "quantity", "operation", "return_view"}
                                and bool(request.form.get("_csrf_token"))
                                and all(len(request.form.getlist(key)) == 1 for key in request.form)
                                and type(kwargs.get("quantity")) is str
                                and request.form.get("quantity") == kwargs["quantity"]):
                            try:
                                submitted_revision = int(request.form.get("expected_revision", ""))
                                submitted_quantity = int(request.form["quantity"])
                            except (TypeError, ValueError):
                                pass  # The native body retains its ordinary input feedback.
                            else:
                                if submitted_revision == expected and submitted_quantity >= 0:
                                    native_inventory_receipt_invocation = True
                                    native_inventory_item_id = item_id
                                    native_inventory_quantity = submitted_quantity
            # These edits retain the fresh source checks inside the reservation.
            with ordinary_state_action_observation(self, current, enabled=(
                    (owns_reservation and native_routine) or native_avatar
                    or native_resource_invocation or native_inventory_quantity_invocation),
                    recheck_issued_authority=recheck_notes or native_vitals_invocation):
                if native_inventory_quantity_invocation:
                    g.pop("prepared_inventory_quantity_consumed", None)
                    g.prepared_inventory_quantity_invocation = (
                        self, current, expected, item_id, kwargs.get("quantity"),
                        kwargs.get("delta"), kwargs.get("updated_by_user_id"))
                try:
                    result = method(self, current, *args, **kwargs)
                except BaseException:
                    if native_inventory_quantity_invocation:
                        g.pop("prepared_inventory_quantity_consumed", None)
                    raise
                finally:
                    if native_inventory_quantity_invocation:
                        g.pop("prepared_inventory_quantity_invocation", None)
                if native_inventory_quantity_invocation:
                    consumed_quantity = g.pop("prepared_inventory_quantity_consumed", None)
                    if consumed_quantity is not None:
                        # Resolve only the retained authentic completed app's raw namespace.
                        quantity_app_namespace = (_INVENTORY_APP_NAMESPACE
                            if _INVENTORY_APP_NAMESPACE is not None and _INVENTORY_PACKAGE_NAMESPACE is not None
                            and _inventory_sys.modules is _INVENTORY_SYS_MODULES
                            and _INVENTORY_SYS_MODULES.get("player_wiki.app") is _INVENTORY_APP
                            and _INVENTORY_SYS_MODULES.get("player_wiki") is _INVENTORY_PACKAGE
                            and vars(_INVENTORY_APP) is _INVENTORY_APP_NAMESPACE
                            and vars(_INVENTORY_PACKAGE) is _INVENTORY_PACKAGE_NAMESPACE
                            and _INVENTORY_PACKAGE_NAMESPACE.get("app") is _INVENTORY_APP else None)
                        quantity_original_module = globals().get("_INVENTORY_ORIGINAL_QUANTITY_MODULE")
                        quantity_module = (quantity_app_namespace.get("_native_inventory_quantity_write_module")
                            if quantity_app_namespace is not None else None)
                        quantity_namespace = None
                        if (type(quantity_original_module) is _InventoryModuleType
                                and quantity_module is quantity_original_module
                                and type(quantity_module) is _InventoryModuleType
                                and _INVENTORY_SYS_MODULES.get("player_wiki.prepared_character_inventory_writes") is quantity_module
                                and _INVENTORY_PACKAGE_NAMESPACE.get("prepared_character_inventory_writes") is quantity_module):
                            quantity_namespace = vars(quantity_module)
                            if (quantity_namespace.get("_OWN_MODULE") is not quantity_module
                                    or quantity_namespace.get("_OWN_NAMESPACE") is not quantity_namespace):
                                quantity_namespace = None
                        quantity_original = None
                        if quantity_namespace is not None:
                            quantity_original = quantity_namespace.get("_ORIGINAL_POLICY_RECIPE")
                        quantity_abi = (quantity_app_namespace.get("_NATIVE_INVENTORY_QUANTITY_POLICY")
                            if quantity_namespace is not None else None)
                        quantity_callback = None
                        quantity_callback_ready = False
                        if (type(quantity_original) is tuple and len(quantity_original) == 8
                                and quantity_original[5] is quantity_namespace
                                and type(quantity_original[0]) is _InventoryFunctionType):
                            quantity_callback = quantity_original[0]
                            quantity_callback_ready = (quantity_namespace.get("native_policy") is quantity_callback
                                and type(quantity_abi) is tuple and len(quantity_abi) == 3 and quantity_abi[0] is quantity_module
                                and quantity_abi[1] is quantity_callback and quantity_abi[2] is quantity_original
                                and _inventory_recipe_matches(quantity_original, quantity_callback))
                        if (type(consumed_quantity) is not tuple or len(consumed_quantity) != 3
                                or consumed_quantity[0] is not self or consumed_quantity[1] is not current
                                or consumed_quantity[2] is not result or not quantity_callback_ready
                                or not quantity_callback()):
                            # Metadata only: the intended CAS invalidated the old head.
                            raise CharacterStateConflictError("Prepared Inventory recipe changed before commit.")
                if (native_inventory_quantity_invocation
                        and not (_native_policies(self) and _native_inventory_quantity_policies(self))):
                    # Still inside the owned transaction: recipe drift rolls
                    # back any state/epoch write rather than replaying the body.
                    raise CharacterStateConflictError("Character source recipe changed before saving.")
                from .prepared_character_runtime import close_prepared_write_context
                close_prepared_write_context(current.definition.campaign_slug,
                                             current.definition.character_slug)
        # This is a historical commit receipt, never current read authority.
        # An ambient reservation, custom service/store or failed commit cannot
        # acknowledge a Notes save. Exiting the owned context above commits.
        if (native_notes_invocation and _native_policies(self) and _native_notes_policies(self)
                and type(self.state_store) is CharacterStateStore
                and type(result) is CharacterStateRecord
                and type(expected) is int and result.revision == expected + 1
                and result.campaign_slug == current.definition.campaign_slug
                and result.character_slug == current.definition.character_slug
                and result.updated_by_user_id == kwargs.get("updated_by_user_id")
                and not get_db().in_transaction):
            from flask import g, has_request_context
            if has_request_context():
                g.character_notes_committed_result = (expected, result)
        # The Vitals receipt follows the owned commit of the sheet and
        # both live view revisions.
        if (native_vitals_invocation and _native_policies(self)
                and type(self.state_store) is CharacterStateStore
                and type(result) is CharacterStateRecord
                and type(expected) is int and result.revision == expected + 1
                and result.campaign_slug == current.definition.campaign_slug
                and result.character_slug == current.definition.character_slug
                and result.updated_by_user_id == kwargs.get("updated_by_user_id")
                and type(result.state) is dict and type(result.state.get("vitals")) is dict
                and type(result.state["vitals"].get("current_hp")) is int
                and result.state["vitals"]["current_hp"] > 0
                and not get_db().in_transaction):
            from flask import g
            g.character_vitals_committed_result = (expected, result)
        if (native_resource_invocation and _native_policies(self)
                and type(self.state_store) is CharacterStateStore
                and type(result) is CharacterStateRecord
                and type(expected) is int and result.revision == expected + 1
                and result.campaign_slug == current.definition.campaign_slug
                and result.character_slug == current.definition.character_slug
                and result.updated_by_user_id == kwargs.get("updated_by_user_id")
                and not get_db().in_transaction):
            rows = result.state.get("resources") if type(result.state) is dict else None
            matches = ([row for row in rows if type(row) is dict and row.get("id") == native_resource_id]
                       if type(rows) is list else [])
            # Shape only narrows acknowledgement; the native action owns authority/range.
            if (len(matches) == 1 and type(matches[0].get("max")) is int and matches[0]["max"] > 0
                    and type(matches[0].get("current")) is int
                    and 0 <= matches[0]["current"] <= matches[0]["max"]):
                from flask import g
                g.character_resource_committed_result = (expected, native_resource_id, result)
        if (native_inventory_receipt_invocation and _native_policies(self)
                and _native_inventory_quantity_policies(self)
                and type(self.state_store) is CharacterStateStore
                and type(result) is CharacterStateRecord
                and type(expected) is int and expected > 0
                and type(result.revision) is int and result.revision == expected + 1
                and type(result.updated_by_user_id) is int
                and result.campaign_slug == current.definition.campaign_slug
                and result.character_slug == current.definition.character_slug
                and result.updated_by_user_id == kwargs.get("updated_by_user_id")
                and not get_db().in_transaction):
            rows = result.state.get("inventory") if type(result.state) is dict else None
            matches = ([row for row in rows if type(row) is dict and row.get("id") == native_inventory_item_id]
                       if type(rows) is list else [])
            if (len(matches) == 1 and type(matches[0].get("quantity")) is int
                    and matches[0]["quantity"] >= 0 and matches[0]["quantity"] == native_inventory_quantity):
                from flask import g
                # Historical owned commit proof; never current numeric/read authority.
                g.character_inventory_committed_result = (
                    expected, native_inventory_item_id, native_inventory_quantity, result)
        return result
    return wrapped


for _action_name in (
    "normalize_legacy_state",
    "update_vitals", "update_xianxia_dying_rounds", "update_xianxia_active_state",
    "update_feature_state", "update_divine_avatar_form", "update_resource",
    "update_spell_slots", "flexible_casting", "use_spell_slot_item_action", "update_inventory_quantity", "update_item_uses", "item_spell_action", "use_item_action", "prepared_item_action", "artificer_assignment_action",
    "add_xianxia_inventory_item", "update_xianxia_inventory_item",
    "remove_xianxia_inventory_item", "update_xianxia_inventory_quantity",
    "update_xianxia_inventory_equipped_state", "update_currency",
    "update_player_notes", "update_personal_details", "save_character_sheet_edit",
    "apply_rest",
):
    setattr(
        CharacterStateService, _action_name,
        _committed_state_action(getattr(CharacterStateService, _action_name)),
    )


# Trusted import-time declarations, before app construction or extensions.
# Keyword defaults here are only native None/bool atoms; keep their values as
# well as their dict identities so an in-place edit cannot be adopted later.
_NATIVE_CHECKED_HP_METHODS = tuple(
    (name, declaration, function, function.__code__, function.__defaults__,
     function.__kwdefaults__, tuple((function.__kwdefaults__ or {}).items()),
     function.__closure__, tuple((cell, cell.cell_contents) for cell in function.__closure__ or ()))
    for name, declaration in tuple((name, vars(CharacterStateService)[name]) for name in (
        "current_authority", "_require_field", "update_vitals", "_apply_vitals_update",
        "_apply_final_hp_transition", "_replace_state", "state_store_connection"))
        + (("_update_vitals_body", CharacterStateService.update_vitals.__wrapped__),)
    for function in (declaration.__func__ if type(declaration) is staticmethod else declaration,)
)


_NATIVE_CHECKED_SLOT_METHODS = tuple(
    (name, function, function.__code__, function.__defaults__, function.__kwdefaults__,
     tuple((function.__kwdefaults__ or {}).items()), function.__closure__,
     tuple((cell, cell.cell_contents) for cell in function.__closure__ or ()))
    for name, function in tuple((name, vars(CharacterStateService)[name]) for name in (
        "_require_resource", "update_spell_slots", "_apply_spell_slots_update"))
        + (("_update_spell_slots_body", CharacterStateService.update_spell_slots.__wrapped__),)
)


_NATIVE_CHECKED_RESOURCE_METHODS = tuple(
    (name, declaration, function, function.__code__, function.__defaults__,
     function.__kwdefaults__, tuple((function.__kwdefaults__ or {}).items()),
     function.__closure__, tuple((cell, cell.cell_contents) for cell in function.__closure__ or ()))
    for name, declaration in tuple((name, vars(CharacterStateService)[name]) for name in (
        "_require_resource", "update_resource", "_apply_resource_update", "_find_by_id"))
        + (("_update_resource_body", CharacterStateService.update_resource.__wrapped__),)
    for function in (declaration.__func__ if type(declaration) is staticmethod else declaration,)
)


_NATIVE_CHECKED_INVENTORY_QUANTITY_METHODS = tuple(
    (name, declaration, function, function.__code__, function.__defaults__,
     function.__kwdefaults__, tuple((function.__kwdefaults__ or {}).items()),
     function.__closure__, tuple((cell, cell.cell_contents) for cell in function.__closure__ or ()))
    for name, declaration in tuple((name, vars(CharacterStateService)[name]) for name in (
        "update_inventory_quantity", "_apply_inventory_quantity_update", "_find_by_id"))
        + (("_update_inventory_quantity_body", CharacterStateService.update_inventory_quantity.__wrapped__),)
    for function in (declaration.__func__ if type(declaration) is staticmethod else declaration,)
)


_NATIVE_CHECKED_NOTES_METHODS = tuple(
    (name, declaration, function, function.__code__, function.__defaults__,
     function.__kwdefaults__, tuple((function.__kwdefaults__ or {}).items()),
     function.__closure__, tuple((cell, cell.cell_contents) for cell in function.__closure__ or ()))
    for name, declaration in tuple((name, vars(CharacterStateService)[name]) for name in (
        "update_player_notes", "_apply_player_notes_update"))
        + (("_update_player_notes_body", CharacterStateService.update_player_notes.__wrapped__),)
    for function in (declaration.__func__ if type(declaration) is staticmethod else declaration,)
)
_NATIVE_CHECKED_NOTES_SANITIZER = (sanitize_rich_markdown, sanitize_rich_markdown.__code__)


_NATIVE_CHECKED_REST_METHODS = tuple(
    (name, declaration, function, function.__code__, function.__defaults__,
     function.__kwdefaults__, tuple((function.__kwdefaults__ or {}).items()),
     function.__closure__, tuple((cell, cell.cell_contents) for cell in function.__closure__ or ()))
    for name, declaration in tuple((name, vars(CharacterStateService)[name]) for name in (
        "preview_rest", "_rest_preview_with_state", "apply_rest", "_require_rest_authority",
        "_evaluate_rest_transition",
        "_rest_adjustments_from_state", "_rest_hit_dice_state", "_rest_item_use_rows",
        "_qualified_item_hd_bonus", "_verified_hit_die_faces", "_verified_character_level",
        "_hit_dice_authorized", "_should_reset_resource", "_reset_resource_value",
        "_normalize_rest_type", "_rest_label", "_resource_value_text", "_spell_level_label"))
        + (("_apply_rest_body", CharacterStateService.apply_rest.__wrapped__),)
    for function in (declaration.__func__ if type(declaration) in (staticmethod, classmethod) else declaration,)
)
