from __future__ import annotations

from dataclasses import replace
from contextlib import contextmanager
import re
from collections import Counter, defaultdict
from typing import Any, Callable

from yaml import YAMLError

from ._native_read_policy import _capture_function_recipe, _function_recipe_matches
from .campaign_combat_store import (
    CampaignCombatConflictError,
    CampaignCombatRevisionConflictError,
    CampaignCombatStore,
)
from .character_adjustments import effective_recoverable_max_hp
from .db import get_db
from .character_repository import CharacterRepository
from .character_profile import profile_class_level_text
from .character_store import (
    CharacterStateConflictError, source_write_transaction, source_writer_reserved,
)
from .character_state_service import CharacterStateService
from .combat_models import (
    COMBAT_SOURCE_KIND_CHARACTER,
    COMBAT_SOURCE_KIND_DM_STATBLOCK,
    COMBAT_SOURCE_KIND_MANUAL_NPC,
    COMBAT_SOURCE_KIND_SYSTEMS_MONSTER,
    COMBAT_SOURCE_KINDS,
    CampaignCombatConditionRecord,
    CampaignCombatantRecord,
    CampaignCombatantResourceCounterRecord,
    CampaignCombatantResourceNoteRecord,
    CampaignCombatTrackerRecord,
    combat_turn_order_key,
)
from .combat_npc_resources import NpcResourceCounterSeed, NpcResourceNoteSeed
from .divine_avatar_forms import divine_avatar_forms_state_from

MOVEMENT_VALUE_PATTERN = re.compile(r"(?P<distance>\d+)")


class CampaignCombatValidationError(ValueError):
    pass


def _require_committed_combat_ruleset(campaign_slug, connection):
    from .committed_publication import _config_system_code, active
    from .system_policy import supports_combat_tracker

    if active(connection) and not supports_combat_tracker(
        _config_system_code(campaign_slug, connection=connection),
    ):
        raise CampaignCombatValidationError("Combat automation is unavailable for this campaign's ruleset.")


@contextmanager
def _combat_source_write_transaction(campaign_slug):
    try:
        with source_write_transaction(campaign_slug=campaign_slug) as connection:
            _require_committed_combat_ruleset(campaign_slug, connection)
            yield
    except CharacterStateConflictError as exc:
        raise CampaignCombatValidationError(str(exc)) from exc


def parse_combat_movement_total(value: Any | None) -> int:
    normalized = str(value or "").strip()
    distances = [
        int(match.group("distance"))
        for match in MOVEMENT_VALUE_PATTERN.finditer(normalized)
    ]
    return max(distances) if distances else 0


def extract_combat_dexterity_modifier(stats: dict[str, Any]) -> int:
    raw_ability_scores = stats.get("ability_scores") or {}
    if not isinstance(raw_ability_scores, dict):
        return 0
    ability_scores = dict(raw_ability_scores)
    dexterity = (
        ability_scores.get("dex")
        or ability_scores.get("DEX")
        or ability_scores.get("dexterity")
        or ability_scores.get("Dexterity")
        or ability_scores.get("DEXTERITY")
        or {}
    )
    if isinstance(dexterity, (int, float, str)):
        raw_modifier = None
        raw_score = dexterity
    elif isinstance(dexterity, dict):
        raw_modifier = dexterity.get("modifier")
        raw_score = dexterity.get("score")
    else:
        return 0
    if raw_modifier is not None and str(raw_modifier).strip() != "":
        try:
            return int(raw_modifier)
        except (TypeError, ValueError):
            return 0
    if raw_score is None or str(raw_score).strip() == "":
        return 0
    try:
        return (int(raw_score) - 10) // 2
    except (TypeError, ValueError):
        return 0


def build_character_combat_seed(definition: object) -> dict[str, int | str]:
    stats = dict(getattr(definition, "stats", {}) or {})
    return {
        "source_ref": str(getattr(definition, "character_slug", "") or ""),
        "display_name": str(getattr(definition, "name", "") or ""),
        "initiative_bonus": int(stats.get("initiative_bonus") or 0),
        "dexterity_modifier": extract_combat_dexterity_modifier(stats),
        "max_hp": effective_recoverable_max_hp(stats, int(stats.get("max_hp") or 0)),
        "movement_total": parse_combat_movement_total(stats.get("speed")),
    }


def build_character_combat_snapshot(record: object, *, source_authority: Any | None = None) -> dict[str, int | str]:
    definition = getattr(record, "definition", None)
    from .committed_publication import active
    from .system_policy import is_xianxia_system
    activated = active()
    if not activated or is_xianxia_system(getattr(definition, "system", "")):
        seed = build_character_combat_seed(definition)
        state_record = getattr(record, "state_record", None)
        state = dict(getattr(state_record, "state", {}) or {})
        vitals = dict(state.get("vitals") or {})
        return {
            **seed,
            "current_hp": int(vitals.get("current_hp") or 0),
            "temp_hp": int(vitals.get("temp_hp") or 0),
        }
    if source_authority is None:
        raise CampaignCombatValidationError("Character numeric authority is unavailable for Combat.")
    required = {
        "initiative_bonus": "stats.initiative_bonus",
        "dexterity_modifier": "stats.ability_scores.dex.modifier",
        "max_hp": "stats.max_hp",
        "movement_total": "stats.speed",
    }
    values: dict[str, int] = {}
    for label, path in required.items():
        status = source_authority.field_status(path)
        if not status.is_effective:
            raise CampaignCombatValidationError("Character numeric values need manager repair before Combat automation.")
        if label == "movement_total":
            if MOVEMENT_VALUE_PATTERN.search(str(status.effective if status.effective is not None else "")) is None:
                raise CampaignCombatValidationError("Movement speed needs manager repair before Combat automation.")
            values[label] = parse_combat_movement_total(status.effective)
        else:
            values[label] = int(status.effective)
    state_record = getattr(record, "state_record", None)
    state = dict(getattr(state_record, "state", {}) or {})
    vitals = dict(state.get("vitals") or {})
    current_hp = int(vitals.get("current_hp") or 0)
    temp_hp = int(vitals.get("temp_hp") or 0)
    if current_hp < 0 or current_hp > values["max_hp"] or temp_hp < 0:
        raise CampaignCombatValidationError("Character HP needs review before Combat automation.")
    return {
        "source_ref": str(getattr(definition, "character_slug", "") or ""),
        "display_name": str(getattr(definition, "name", "") or ""),
        **values,
        "current_hp": current_hp,
        "temp_hp": temp_hp,
    }


def project_player_combatant(
    combatant: CampaignCombatantRecord, record: object, *, source_authority: Any | None = None,
) -> CampaignCombatantRecord:
    snapshot = build_character_combat_snapshot(record, source_authority=source_authority)
    return apply_player_combat_snapshot(combatant, snapshot)


def apply_player_combat_snapshot(combatant: CampaignCombatantRecord,
                                 snapshot: dict[str, int | str]) -> CampaignCombatantRecord:
    return replace(
        combatant,
        display_name=str(snapshot["display_name"]),
        initiative_bonus=int(snapshot["initiative_bonus"]),
        dexterity_modifier=int(snapshot["dexterity_modifier"]),
        current_hp=int(snapshot["current_hp"]),
        max_hp=int(snapshot["max_hp"]),
        temp_hp=int(snapshot["temp_hp"]),
        movement_total=int(snapshot["movement_total"]),
        movement_remaining=min(combatant.movement_remaining, int(snapshot["movement_total"])),
    )


def _normalize_seed_int(
    value: Any | None,
    *,
    label: str,
    default: int | None,
    minimum: int | None = 0,
) -> int:
    normalized = "" if value is None else str(value).strip()
    if not normalized:
        if default is None:
            raise CampaignCombatValidationError(f"{label} is required.")
        parsed = default
    else:
        try:
            parsed = int(normalized)
        except ValueError as exc:
            raise CampaignCombatValidationError(f"{label} must be a whole number.") from exc
    if minimum is not None and parsed < minimum:
        raise CampaignCombatValidationError(f"{label} must be {minimum} or higher.")
    return parsed


def normalize_npc_resource_counter_seeds(
    seeds: list[object] | tuple[object, ...],
) -> tuple[NpcResourceCounterSeed, ...]:
    normalized_seeds: list[NpcResourceCounterSeed] = []
    seen_keys: set[str] = set()
    for seed in seeds:
        resource_key = str(getattr(seed, "resource_key", "") or "").strip()
        label = str(getattr(seed, "label", "") or "").strip()
        if not resource_key or not label or resource_key in seen_keys:
            continue
        max_value = _normalize_seed_int(
            getattr(seed, "max_value", None),
            label=f"{label} maximum",
            default=None,
            minimum=1,
        )
        current_value = _normalize_seed_int(
            getattr(seed, "current_value", None),
            label=f"{label} current value",
            default=max_value,
            minimum=0,
        )
        reset_kind = str(getattr(seed, "reset_kind", "source") or "").strip()
        recharge_threshold_raw = getattr(seed, "recharge_threshold", None)
        if reset_kind not in {"source", "daily", "recharge_d6"}:
            raise CampaignCombatValidationError(f"{label} has an invalid reset kind.")
        recharge_threshold: int | None = None
        if reset_kind == "recharge_d6":
            recharge_threshold = _normalize_seed_int(
                recharge_threshold_raw,
                label=f"{label} recharge threshold",
                default=None,
                minimum=2,
            )
            if recharge_threshold > 6:
                raise CampaignCombatValidationError(
                    f"{label} recharge threshold must be 6 or lower."
                )
            if current_value != 1 or max_value != 1:
                raise CampaignCombatValidationError(
                    f"{label} recharge counters must be one-use counters."
                )
        elif recharge_threshold_raw is not None:
            raise CampaignCombatValidationError(
                f"{label} cannot have a recharge threshold without recharge reset metadata."
            )
        seen_keys.add(resource_key)
        normalized_seeds.append(
            NpcResourceCounterSeed(
                resource_key=resource_key[:80],
                label=label[:120],
                current_value=min(current_value, max_value),
                max_value=max_value,
                reset_label=(
                    ("Recharge 6" if recharge_threshold == 6 else f"Recharge {recharge_threshold}\u20136")
                    if recharge_threshold is not None
                    else str(getattr(seed, "reset_label", "") or "").strip()[:80]
                ),
                source_label=str(getattr(seed, "source_label", "") or "").strip()[:120],
                reset_kind=reset_kind,
                recharge_threshold=recharge_threshold,
            )
        )
    return tuple(normalized_seeds)


def normalize_npc_resource_note_seeds(
    seeds: list[object] | tuple[object, ...],
) -> tuple[NpcResourceNoteSeed, ...]:
    normalized_seeds: list[NpcResourceNoteSeed] = []
    seen_notes: set[tuple[str, str]] = set()
    for seed in seeds:
        label = str(getattr(seed, "label", "") or "").strip()
        note = str(getattr(seed, "note", "") or "").strip()
        if not label or not note:
            continue
        note_key = (label.lower(), note.lower())
        if note_key in seen_notes:
            continue
        seen_notes.add(note_key)
        normalized_seeds.append(
            NpcResourceNoteSeed(
                label=label[:120],
                note=note[:300],
                source_label=str(getattr(seed, "source_label", "") or "").strip()[:120],
            )
        )
    return tuple(normalized_seeds)


class CampaignCombatService:
    def __init__(
        self,
        store: CampaignCombatStore,
        character_repository: CharacterRepository,
        character_state_service: CharacterStateService,
        *,
        session_revision_callback: Callable[..., None] | None = None,
    ) -> None:
        self.store = store
        self.character_repository = character_repository
        self.character_state_service = character_state_service
        self.session_revision_callback = session_revision_callback
        self.source_resolver = None

    def get_tracker(self, campaign_slug: str) -> CampaignCombatTrackerRecord:
        _require_committed_combat_ruleset(campaign_slug, get_db())
        # An encounter write owns the transition from empty observation to a
        # persisted tracker. Reading state cannot initialize it.
        return self.store.get_tracker(campaign_slug) or CampaignCombatTrackerRecord.empty(campaign_slug)

    def get_live_revision(self, campaign_slug: str) -> int:
        return self.get_tracker(campaign_slug).revision

    def list_combatants(self, campaign_slug: str) -> list[CampaignCombatantRecord]:
        return self.store.list_combatants(campaign_slug)

    def get_combatant(self, campaign_slug: str, combatant_id: int) -> CampaignCombatantRecord | None:
        return self.store.get_combatant(campaign_slug, combatant_id)

    def list_conditions_by_combatant(
        self,
        campaign_slug: str,
        *,
        combatant_ids: list[int] | None = None,
    ) -> dict[int, list[CampaignCombatConditionRecord]]:
        if combatant_ids is None:
            combatants = self.store.list_combatants(campaign_slug)
            combatant_ids = [combatant.id for combatant in combatants]
        conditions = self.store.list_conditions(
            campaign_slug,
            combatant_ids=combatant_ids,
        )
        grouped: dict[int, list[CampaignCombatConditionRecord]] = defaultdict(list)
        for condition in conditions:
            grouped[condition.combatant_id].append(condition)
        return dict(grouped)

    def list_resource_counters_by_combatant(
        self,
        campaign_slug: str,
        *,
        combatant_ids: list[int] | None = None,
    ) -> dict[int, list[CampaignCombatantResourceCounterRecord]]:
        if combatant_ids is None:
            combatants = self.store.list_combatants(campaign_slug)
            combatant_ids = [combatant.id for combatant in combatants]
        counters = self.store.list_resource_counters(
            campaign_slug,
            combatant_ids=combatant_ids,
        )
        grouped: dict[int, list[CampaignCombatantResourceCounterRecord]] = defaultdict(list)
        for counter in counters:
            grouped[counter.combatant_id].append(counter)
        return dict(grouped)

    def list_resource_notes_by_combatant(
        self,
        campaign_slug: str,
        *,
        combatant_ids: list[int] | None = None,
    ) -> dict[int, list[CampaignCombatantResourceNoteRecord]]:
        if combatant_ids is None:
            combatants = self.store.list_combatants(campaign_slug)
            combatant_ids = [combatant.id for combatant in combatants]
        notes = self.store.list_resource_notes(
            campaign_slug,
            combatant_ids=combatant_ids,
        )
        grouped: dict[int, list[CampaignCombatantResourceNoteRecord]] = defaultdict(list)
        for note in notes:
            grouped[note.combatant_id].append(note)
        return dict(grouped)

    def list_available_player_characters(self, campaign_slug: str):
        existing_slugs = {
            combatant.character_slug
            for combatant in self.store.list_combatants(campaign_slug)
            if combatant.character_slug
        }
        return [
            record
            for record in self.character_repository.list_visible_characters(campaign_slug, omit_held=True)
            if record.definition.character_slug not in existing_slugs
        ]

    def add_player_character(
        self,
        campaign_slug: str,
        *,
        character_slug: str,
        turn_value: Any | None = None,
        initiative_priority: Any | None = None,
        created_by_user_id: int | None = None,
    ) -> CampaignCombatantRecord:
        from .committed_publication import active
        if active() and not source_writer_reserved(get_db()):
            # Reject malformed request values before waiting for a writer.
            if turn_value is not None and str(turn_value).strip():
                self._parse_int(turn_value, label="Turn value", default=None, minimum=None)
            self._parse_initiative_priority(initiative_priority, default=1)
            with _combat_source_write_transaction(campaign_slug):
                return self.add_player_character(
                    campaign_slug, character_slug=character_slug, turn_value=turn_value,
                    initiative_priority=initiative_priority, created_by_user_id=created_by_user_id,
                )
        _require_committed_combat_ruleset(campaign_slug, get_db())
        record = (self._load_current_player_character(campaign_slug, character_slug)
                  if active() else self.character_repository.get_visible_character(campaign_slug, character_slug))
        if record is None:
            raise CampaignCombatValidationError("Choose a valid player character to add to the tracker.")

        try:
            snapshot = self._build_player_character_snapshot(record)
        except ValueError as exc:
            raise CampaignCombatValidationError(str(exc)) from exc
        normalized_turn_value = self._parse_int(
            turn_value,
            label="Turn value",
            default=snapshot["initiative_bonus"],
            minimum=None,
        )
        normalized_initiative_priority = self._parse_initiative_priority(
            initiative_priority,
            default=1,
        )

        try:
            with get_db() as connection:
                self.store.ensure_tracker(
                    campaign_slug,
                    updated_by_user_id=created_by_user_id,
                    commit=False,
                )
                combatant = self.store.create_combatant(
                    campaign_slug,
                    combatant_type="player_character",
                    character_slug=record.definition.character_slug,
                    player_detail_visible=True,
                    source_kind=COMBAT_SOURCE_KIND_CHARACTER,
                    source_ref=record.definition.character_slug,
                    display_name=record.definition.name,
                    turn_value=normalized_turn_value,
                    initiative_bonus=snapshot["initiative_bonus"],
                    dexterity_modifier=snapshot["dexterity_modifier"],
                    initiative_priority=normalized_initiative_priority,
                    current_hp=snapshot["current_hp"],
                    max_hp=snapshot["max_hp"],
                    temp_hp=snapshot["temp_hp"],
                    movement_total=snapshot["movement_total"],
                    movement_remaining=snapshot["movement_total"],
                    created_by_user_id=created_by_user_id,
                    commit=False,
                )
                self.store.bump_tracker_revision(
                    campaign_slug,
                    updated_by_user_id=created_by_user_id,
                    commit=False,
                )
            return combatant
        except CampaignCombatConflictError as exc:
            raise CampaignCombatValidationError(
                "That player character is already in the combat tracker."
            ) from exc

    def add_npc_combatant(
        self,
        campaign_slug: str,
        *,
        display_name: str,
        turn_value: Any | None,
        initiative_bonus: Any | None = 0,
        dexterity_modifier: Any | None = None,
        initiative_priority: Any | None = None,
        current_hp: Any | None,
        max_hp: Any | None,
        temp_hp: Any | None = 0,
        movement_total: Any | None = 0,
        source_kind: str = COMBAT_SOURCE_KIND_MANUAL_NPC,
        source_ref: str = "",
        display_name_is_override: bool = False,
        turn_value_is_override: bool = False,
        resource_counter_seeds: list[object] | None = None,
        resource_note_seeds: list[object] | None = None,
        created_by_user_id: int | None = None,
    ) -> CampaignCombatantRecord:
        _require_committed_combat_ruleset(campaign_slug, get_db())
        normalized_name = (display_name or "").strip()
        if not normalized_name:
            raise CampaignCombatValidationError("NPC name is required.")

        normalized_turn_value = self._parse_int(turn_value, label="Turn value", default=0, minimum=None)
        normalized_initiative_bonus = self._parse_int(
            initiative_bonus,
            label="Initiative bonus",
            default=0,
            minimum=None,
        )
        normalized_dexterity_modifier = self._parse_int(
            dexterity_modifier,
            label="Dexterity modifier",
            default=normalized_initiative_bonus,
            minimum=None,
        )
        normalized_initiative_priority = self._parse_initiative_priority(
            initiative_priority,
            default=1,
        )
        normalized_max_hp = self._parse_int(max_hp, label="Max HP", default=None, minimum=0)
        normalized_current_hp = self._parse_int(
            current_hp,
            label="Current HP",
            default=normalized_max_hp,
            minimum=0,
        )
        normalized_temp_hp = self._parse_int(temp_hp, label="Temp HP", default=0, minimum=0)
        normalized_movement_total = self._parse_int(
            movement_total,
            label="Movement",
            default=0,
            minimum=0,
        )
        normalized_source_kind = str(source_kind or "").strip() or COMBAT_SOURCE_KIND_MANUAL_NPC
        if normalized_source_kind not in COMBAT_SOURCE_KINDS:
            raise CampaignCombatValidationError("Choose a valid NPC source.")
        normalized_source_ref = str(source_ref or "").strip()
        if normalized_source_kind == COMBAT_SOURCE_KIND_MANUAL_NPC:
            normalized_source_ref = ""
        if normalized_current_hp > normalized_max_hp:
            raise CampaignCombatValidationError("Current HP cannot exceed max HP.")
        normalized_counter_seeds = self._normalize_resource_counter_seeds(resource_counter_seeds or [])
        normalized_note_seeds = self._normalize_resource_note_seeds(resource_note_seeds or [])
        if normalized_source_kind == COMBAT_SOURCE_KIND_MANUAL_NPC:
            normalized_counter_seeds = []
            normalized_note_seeds = []

        from .committed_publication import active
        if active() and normalized_source_kind != COMBAT_SOURCE_KIND_MANUAL_NPC:
            if self.source_resolver is None:
                raise CampaignCombatValidationError("Combat source resolver is unavailable.")
            try:
                if not source_writer_reserved(get_db()):
                    basis = self.source_resolver.resolve_source_for_action(
                        campaign_slug, normalized_source_kind, normalized_source_ref,
                        require_reservation=False,
                    )
                    with _combat_source_write_transaction(campaign_slug):
                        locked = self.source_resolver.resolve_source_for_action(
                            campaign_slug, normalized_source_kind, normalized_source_ref,
                        )
                        if locked.source_version != basis.source_version:
                            raise CampaignCombatValidationError("NPC source changed. Refresh before adding it.")
                        return self.add_npc_combatant(
                            campaign_slug, display_name=display_name, turn_value=turn_value,
                            initiative_bonus=initiative_bonus,
                            dexterity_modifier=dexterity_modifier,
                            initiative_priority=initiative_priority, current_hp=current_hp,
                            max_hp=max_hp, temp_hp=temp_hp, movement_total=movement_total,
                            source_kind=source_kind, source_ref=source_ref,
                            display_name_is_override=display_name_is_override,
                            turn_value_is_override=turn_value_is_override,
                            resource_counter_seeds=resource_counter_seeds,
                            resource_note_seeds=resource_note_seeds,
                            created_by_user_id=created_by_user_id,
                        )
                locked = self.source_resolver.resolve_source_for_action(
                    campaign_slug, normalized_source_kind, normalized_source_ref,
                )
            except ValueError as exc:
                raise CampaignCombatValidationError(str(exc)) from exc
            if (
                (not display_name_is_override and normalized_name != locked.display_name)
                or (not turn_value_is_override and normalized_turn_value != locked.initiative_bonus)
                or
                normalized_initiative_bonus != locked.initiative_bonus
                or normalized_dexterity_modifier != locked.dexterity_modifier
                or normalized_max_hp != locked.max_hp
                or normalized_current_hp != locked.current_hp
                or normalized_temp_hp != locked.temp_hp
                or normalized_movement_total != locked.movement_total
                or tuple(normalized_counter_seeds) != locked.resource_counter_seeds
                or tuple(normalized_note_seeds) != locked.resource_note_seeds
            ):
                raise CampaignCombatValidationError("NPC source changed. Refresh before adding it.")

        with get_db() as connection:
            self.store.ensure_tracker(
                campaign_slug,
                updated_by_user_id=created_by_user_id,
                commit=False,
            )
            combatant = self.store.create_combatant(
                campaign_slug,
                combatant_type="npc",
                player_detail_visible=False,
                source_kind=normalized_source_kind,
                source_ref=normalized_source_ref,
                display_name=normalized_name,
                turn_value=normalized_turn_value,
                initiative_bonus=normalized_initiative_bonus,
                dexterity_modifier=normalized_dexterity_modifier,
                initiative_priority=normalized_initiative_priority,
                current_hp=normalized_current_hp,
                max_hp=normalized_max_hp,
                temp_hp=normalized_temp_hp,
                movement_total=normalized_movement_total,
                movement_remaining=normalized_movement_total,
                created_by_user_id=created_by_user_id,
                commit=False,
            )
            self.store.create_resource_counters(
                combatant.id,
                normalized_counter_seeds,
                created_by_user_id=created_by_user_id,
                commit=False,
            )
            self.store.create_resource_notes(
                combatant.id,
                normalized_note_seeds,
                created_by_user_id=created_by_user_id,
                commit=False,
            )
            self.store.bump_tracker_revision(
                campaign_slug,
                updated_by_user_id=created_by_user_id,
                commit=False,
            )
        return combatant

    def update_turn_value(
        self,
        campaign_slug: str,
        combatant_id: int,
        *,
        expected_revision: int | None = None,
        turn_value: Any | None,
        initiative_priority: Any | None = None,
        updated_by_user_id: int | None = None,
    ) -> CampaignCombatantRecord:
        combatant = self._require_combatant(campaign_slug, combatant_id)
        normalized_turn_value = self._parse_int(
            turn_value,
            label="Turn value",
            default=combatant.turn_value,
            minimum=None,
        )
        normalized_initiative_priority = self._parse_initiative_priority(
            initiative_priority,
            default=combatant.initiative_priority,
        )
        try:
            with get_db() as connection:
                combatant = self.store.update_combatant(
                    campaign_slug,
                    combatant_id,
                    turn_value=normalized_turn_value,
                    initiative_priority=normalized_initiative_priority,
                    expected_revision=expected_revision,
                    updated_by_user_id=updated_by_user_id,
                    commit=False,
                )
                self.store.bump_tracker_revision(
                    campaign_slug,
                    updated_by_user_id=updated_by_user_id,
                    commit=False,
                )
            return combatant
        except CampaignCombatRevisionConflictError:
            raise
        except CampaignCombatConflictError as exc:
            raise CampaignCombatValidationError("That turn value could not be saved.") from exc

    def update_npc_vitals(
        self,
        campaign_slug: str,
        combatant_id: int,
        *,
        expected_revision: int | None = None,
        current_hp: Any | None,
        max_hp: Any | None,
        temp_hp: Any | None = 0,
        movement_total: Any | None = None,
        updated_by_user_id: int | None = None,
    ) -> CampaignCombatantRecord:
        combatant = self._require_combatant(campaign_slug, combatant_id)
        if not combatant.is_npc:
            raise CampaignCombatValidationError("Only NPC vitals can be edited directly here.")

        normalized_max_hp = self._parse_int(max_hp, label="Max HP", default=combatant.max_hp, minimum=0)
        normalized_current_hp = self._parse_int(
            current_hp,
            label="Current HP",
            default=combatant.current_hp,
            minimum=0,
        )
        normalized_temp_hp = self._parse_int(
            temp_hp,
            label="Temp HP",
            default=combatant.temp_hp,
            minimum=0,
        )
        normalized_movement_total = self._parse_int(
            movement_total,
            label="Movement",
            default=combatant.movement_total,
            minimum=0,
        )
        if normalized_current_hp > normalized_max_hp:
            raise CampaignCombatValidationError("Current HP cannot exceed max HP.")

        try:
            with get_db() as connection:
                updated_combatant = self.store.update_combatant(
                    campaign_slug,
                    combatant_id,
                    current_hp=normalized_current_hp,
                    max_hp=normalized_max_hp,
                    temp_hp=normalized_temp_hp,
                    movement_total=normalized_movement_total,
                    movement_remaining=min(combatant.movement_remaining, normalized_movement_total),
                    expected_revision=expected_revision,
                    updated_by_user_id=updated_by_user_id,
                    commit=False,
                )
                self.store.bump_tracker_revision(
                    campaign_slug,
                    updated_by_user_id=updated_by_user_id,
                    commit=False,
                )
            return updated_combatant
        except CampaignCombatRevisionConflictError:
            raise
        except CampaignCombatConflictError as exc:
            raise CampaignCombatValidationError("Those NPC vitals could not be saved.") from exc

    def update_player_character_vitals(
        self,
        campaign_slug: str,
        combatant_id: int,
        *,
        expected_revision: int,
        current_hp: Any | None,
        temp_hp: Any | None,
        hit_dice_current: dict[int, Any] | None = None,
        updated_by_user_id: int | None = None,
    ) -> CampaignCombatantRecord:
        from .committed_publication import active
        if active() and not source_writer_reserved(get_db()):
            with _combat_source_write_transaction(campaign_slug):
                return self.update_player_character_vitals(
                    campaign_slug, combatant_id, expected_revision=expected_revision,
                    current_hp=current_hp, temp_hp=temp_hp,
                    hit_dice_current=hit_dice_current, updated_by_user_id=updated_by_user_id,
                )
        combatant = self._require_combatant(campaign_slug, combatant_id)
        if not combatant.is_player_character or not combatant.character_slug:
            raise CampaignCombatValidationError("Only player-character vitals can be edited here.")

        record = (self._load_current_player_character(campaign_slug, combatant.character_slug)
                  if active() else self.character_repository.get_visible_character(
                      campaign_slug, combatant.character_slug))
        if record is None:
            raise CampaignCombatValidationError("That player character could not be loaded from the campaign data.")

        activated = active(get_db())
        try:
            authority = self.character_state_service.current_authority(record) if activated else None
        except ValueError as exc:
            raise CampaignCombatValidationError(str(exc)) from exc
        max_hp_status = authority.field_status("stats.max_hp") if authority is not None else None
        hp_edit = current_hp is not None or temp_hp is not None
        from .system_policy import is_xianxia_system
        dnd_authority_required = activated and not is_xianxia_system(record.definition.system)
        if dnd_authority_required and hp_edit and (max_hp_status is None or not max_hp_status.is_effective):
            raise CampaignCombatValidationError("Character HP needs manager repair before Combat automation.")
        max_hp = int(max_hp_status.effective) if dnd_authority_required and hp_edit else None
        try:
            with get_db() as connection:
                state_record = self.character_state_service.update_vitals(
                    record,
                    expected_revision=expected_revision,
                    current_hp=current_hp,
                    temp_hp=temp_hp,
                    hit_dice_current=hit_dice_current,
                    updated_by_user_id=updated_by_user_id,
                    commit=False,
                )
                # The Character CAS now holds the writer reservation. The
                # activated path keeps unresolved encounter fields as table
                # state; the closed path refreshes the legacy saved seed.
                current_combatant = self._require_combatant(campaign_slug, combatant_id)
                if (
                    not current_combatant.is_player_character
                    or current_combatant.character_slug != combatant.character_slug
                ):
                    raise CampaignCombatValidationError("Only player-character vitals can be edited here.")
                legacy_snapshot = (build_character_combat_seed(record.definition)
                                   if not dnd_authority_required else None)
                updated_combatant = self.store.update_combatant(
                    campaign_slug,
                    combatant_id,
                    display_name=legacy_snapshot["display_name"] if legacy_snapshot is not None else None,
                    initiative_bonus=legacy_snapshot["initiative_bonus"] if legacy_snapshot is not None else None,
                    dexterity_modifier=legacy_snapshot["dexterity_modifier"] if legacy_snapshot is not None else None,
                    current_hp=(int((state_record.state.get("vitals") or {}).get("current_hp") or 0)
                                if hp_edit or not dnd_authority_required else None),
                    max_hp=legacy_snapshot["max_hp"] if legacy_snapshot is not None else max_hp,
                    temp_hp=(int((state_record.state.get("vitals") or {}).get("temp_hp") or 0)
                             if hp_edit or not dnd_authority_required else None),
                    movement_total=legacy_snapshot["movement_total"] if legacy_snapshot is not None else None,
                    movement_remaining=(min(current_combatant.movement_remaining,
                                            legacy_snapshot["movement_total"])
                                        if legacy_snapshot is not None else None),
                    expected_revision=current_combatant.revision,
                    updated_by_user_id=updated_by_user_id,
                    commit=False,
                )
                self.store.bump_tracker_revision(
                    campaign_slug,
                    updated_by_user_id=updated_by_user_id,
                    commit=False,
                )
                if self.session_revision_callback is not None:
                    self.session_revision_callback(
                        campaign_slug,
                        updated_by_user_id=updated_by_user_id,
                        commit=False,
                    )
            return updated_combatant
        except CampaignCombatConflictError as exc:
            raise CampaignCombatValidationError("That combat tracker row could not be updated.") from exc

    def update_resources(
        self,
        campaign_slug: str,
        combatant_id: int,
        *,
        expected_revision: int | None = None,
        has_action: bool | None = None,
        has_bonus_action: bool | None = None,
        has_reaction: bool | None = None,
        movement_remaining: Any | None = None,
        updated_by_user_id: int | None = None,
    ) -> CampaignCombatantRecord:
        from .committed_publication import active
        if active() and not source_writer_reserved(get_db()):
            with _combat_source_write_transaction(campaign_slug):
                return self.update_resources(
                    campaign_slug, combatant_id, expected_revision=expected_revision,
                    has_action=has_action, has_bonus_action=has_bonus_action,
                    has_reaction=has_reaction, movement_remaining=movement_remaining,
                    updated_by_user_id=updated_by_user_id,
                )
        combatant = self._require_combatant(campaign_slug, combatant_id)
        activated = active()
        if activated and (
            (combatant.is_player_character and combatant.character_slug)
            or (combatant.is_npc and expected_revision is not None)
        ):
            if (type(expected_revision) is not int or expected_revision < 1
                    or combatant.revision != expected_revision):
                raise CampaignCombatRevisionConflictError(
                    "This combatant changed in another combat view. Refresh and try again."
                )
        movement_input = "" if movement_remaining is None else str(movement_remaining).strip()
        normalized_movement_remaining = self._parse_int(
            movement_input,
            label="Remaining movement",
            default=combatant.movement_remaining,
            minimum=0,
        )
        movement_total_for_write = None
        movement_authority_identity = None
        use_stored_movement_limit = not activated or (combatant.is_npc and bool(movement_input))
        if (combatant.is_player_character and combatant.character_slug
                and normalized_movement_remaining != combatant.movement_remaining):
            character_record = (self._load_current_player_character(
                campaign_slug, combatant.character_slug,
            ) if activated else self.character_repository.get_combat_seed_character(
                campaign_slug, combatant.character_slug,
            ))
            if character_record is None:
                raise CampaignCombatValidationError("Character movement source is unavailable.")
            try:
                movement_authority = self.character_state_service.current_authority(character_record)
            except ValueError as exc:
                raise CampaignCombatValidationError("Character movement source is unavailable.") from exc
            if (movement_authority is not None
                    and not movement_authority.field_status("stats.speed").is_effective):
                raise CampaignCombatValidationError("Movement speed needs manager repair before it can change.")
            from .system_policy import is_xianxia_system
            use_stored_movement_limit = use_stored_movement_limit or is_xianxia_system(
                character_record.definition.system
            )
            if activated and not is_xianxia_system(character_record.definition.system):
                if movement_authority is None:
                    raise CampaignCombatValidationError("Movement speed needs manager repair before it can change.")
                speed_status = movement_authority.field_status("stats.speed")
                movement_total_for_write = parse_combat_movement_total(
                    speed_status.effective,
                )
                if MOVEMENT_VALUE_PATTERN.search(
                    str(speed_status.effective if speed_status.effective is not None else "")
                ) is None:
                    raise CampaignCombatValidationError("Movement speed needs manager repair before it can change.")
                if normalized_movement_remaining > movement_total_for_write:
                    raise CampaignCombatValidationError("Remaining movement cannot exceed current speed.")
            movement_authority_identity = movement_authority.identity if movement_authority is not None else None
        if use_stored_movement_limit and normalized_movement_remaining > combatant.movement_total:
            raise CampaignCombatValidationError("Remaining movement cannot exceed total movement.")

        try:
            with get_db() as connection:
                if movement_authority_identity is not None:
                    refreshed_record = (self._load_current_player_character(
                        campaign_slug, combatant.character_slug,
                    ) if activated else self.character_repository.get_combat_seed_character(
                        campaign_slug, combatant.character_slug,
                    ))
                    try:
                        refreshed_authority = (self.character_state_service.current_authority(refreshed_record)
                                               if refreshed_record is not None else None)
                    except ValueError as exc:
                        raise CampaignCombatValidationError("Character movement source changed. Refresh before saving.") from exc
                    if (refreshed_authority is None
                            or refreshed_authority.identity != movement_authority_identity):
                        raise CampaignCombatValidationError("Character movement source changed. Refresh before saving.")
                updated_combatant = self.store.update_combatant(
                    campaign_slug,
                    combatant_id,
                    has_action=combatant.has_action if has_action is None else has_action,
                    has_bonus_action=(combatant.has_bonus_action if has_bonus_action is None
                                      else has_bonus_action),
                    has_reaction=combatant.has_reaction if has_reaction is None else has_reaction,
                    movement_total=movement_total_for_write,
                    movement_remaining=(normalized_movement_remaining
                                        if normalized_movement_remaining != combatant.movement_remaining
                                        else None),
                    expected_revision=expected_revision,
                    updated_by_user_id=updated_by_user_id,
                    commit=False,
                )
                self.store.bump_tracker_revision(
                    campaign_slug,
                    updated_by_user_id=updated_by_user_id,
                    commit=False,
                )
            return updated_combatant
        except CampaignCombatRevisionConflictError:
            raise
        except CampaignCombatConflictError as exc:
            raise CampaignCombatValidationError("Those combat resources could not be saved.") from exc

    def update_npc_resource_counters(
        self,
        campaign_slug: str,
        combatant_id: int,
        *,
        expected_revision: int | None = None,
        counter_values: list[dict[str, Any]],
        updated_by_user_id: int | None = None,
    ) -> list[CampaignCombatantResourceCounterRecord]:
        combatant = self._require_combatant(campaign_slug, combatant_id)
        if not combatant.is_npc:
            raise CampaignCombatValidationError("Only NPC source resources can be edited here.")
        if not isinstance(counter_values, list):
            raise CampaignCombatValidationError("NPC resource counters must be sent as a list.")

        existing_counters = self.store.list_resource_counters(campaign_slug, combatant_ids=[combatant_id])
        counters_by_key = {counter.resource_key: counter for counter in existing_counters}
        if not counters_by_key:
            raise CampaignCombatValidationError("This NPC has no supported source-backed resource counters.")

        values_by_key: dict[str, int] = {}
        for index, counter_value in enumerate(counter_values, start=1):
            if not isinstance(counter_value, dict):
                raise CampaignCombatValidationError(f"NPC resource row {index} must be an object.")
            resource_key = str(counter_value.get("resource_key") or "").strip()
            if not resource_key or resource_key not in counters_by_key:
                raise CampaignCombatValidationError("Choose a valid NPC resource counter.")
            counter = counters_by_key[resource_key]
            current_value = self._parse_int(
                counter_value.get("current_value"),
                label=f"{counter.label} current value",
                default=counter.current_value,
                minimum=0,
            )
            if current_value > counter.max_value:
                raise CampaignCombatValidationError(f"{counter.label} cannot exceed {counter.max_value}.")
            values_by_key[resource_key] = current_value

        if not values_by_key:
            raise CampaignCombatValidationError("Choose at least one NPC resource counter to update.")

        try:
            with get_db() as connection:
                self.store.update_combatant(
                    campaign_slug,
                    combatant_id,
                    expected_revision=expected_revision,
                    updated_by_user_id=updated_by_user_id,
                    commit=False,
                )
                updated_counters = self.store.update_resource_counter_values(
                    campaign_slug,
                    combatant_id,
                    values_by_key,
                    updated_by_user_id=updated_by_user_id,
                    commit=False,
                )
                self.store.bump_tracker_revision(
                    campaign_slug,
                    updated_by_user_id=updated_by_user_id,
                    commit=False,
                )
            return updated_counters
        except CampaignCombatRevisionConflictError:
            raise
        except CampaignCombatConflictError as exc:
            raise CampaignCombatValidationError("Those NPC resources could not be saved.") from exc

    def update_player_detail_visibility(
        self,
        campaign_slug: str,
        combatant_id: int,
        *,
        expected_revision: int | None = None,
        player_detail_visible: bool,
        updated_by_user_id: int | None = None,
    ) -> CampaignCombatantRecord:
        combatant = self._require_combatant(campaign_slug, combatant_id)
        if not combatant.is_npc:
            raise CampaignCombatValidationError("Only NPC combatants can toggle player-facing detail visibility.")

        try:
            with get_db() as connection:
                updated_combatant = self.store.update_combatant(
                    campaign_slug,
                    combatant_id,
                    player_detail_visible=player_detail_visible,
                    expected_revision=expected_revision,
                    updated_by_user_id=updated_by_user_id,
                    commit=False,
                )
                self.store.bump_tracker_revision(
                    campaign_slug,
                    updated_by_user_id=updated_by_user_id,
                    commit=False,
                )
            return updated_combatant
        except CampaignCombatRevisionConflictError:
            raise
        except CampaignCombatConflictError as exc:
            raise CampaignCombatValidationError("That NPC visibility setting could not be saved.") from exc

    def add_condition(
        self,
        campaign_slug: str,
        combatant_id: int,
        *,
        name: str,
        duration_text: str = "",
        created_by_user_id: int | None = None,
        expected_tracker_revision: int | None = None,
    ) -> CampaignCombatConditionRecord:
        normalized_name = (name or "").strip()
        if not normalized_name:
            raise CampaignCombatValidationError("Condition name is required.")
        if len(normalized_name) > 80:
            raise CampaignCombatValidationError("Condition names must stay under 80 characters.")

        normalized_duration = (duration_text or "").strip()
        if len(normalized_duration) > 120:
            raise CampaignCombatValidationError("Condition duration text must stay under 120 characters.")

        with get_db() as connection:
            if expected_tracker_revision is not None:
                if not connection.in_transaction:
                    connection.execute("BEGIN IMMEDIATE")
                _require_committed_combat_ruleset(campaign_slug, connection)
                tracker = self.store.get_tracker(campaign_slug)
                if tracker is None or tracker.revision != expected_tracker_revision:
                    raise CampaignCombatRevisionConflictError(
                        "Combat changed. Review the current conditions before adding one.",
                    )
            self._require_combatant(campaign_slug, combatant_id)
            condition = self.store.create_condition(
                combatant_id,
                name=normalized_name,
                duration_text=normalized_duration,
                created_by_user_id=created_by_user_id,
                commit=False,
            )
            self.store.bump_tracker_revision(
                campaign_slug,
                updated_by_user_id=created_by_user_id,
                commit=False,
            )
        return condition

    def delete_condition(
        self,
        campaign_slug: str,
        condition_id: int,
    ) -> CampaignCombatConditionRecord:
        with get_db() as connection:
            _require_committed_combat_ruleset(campaign_slug, connection)
            condition = self.store.delete_condition(campaign_slug, condition_id, commit=False)
            if condition is None:
                raise CampaignCombatValidationError("That condition could not be found.")
            self.store.bump_tracker_revision(
                campaign_slug,
                commit=False,
            )
        return condition

    def update_condition(
        self,
        campaign_slug: str,
        condition_id: int,
        *,
        name: str,
        duration_text: str = "",
        updated_by_user_id: int | None = None,
    ) -> CampaignCombatConditionRecord:
        normalized_name = (name or "").strip()
        if not normalized_name:
            raise CampaignCombatValidationError("Condition name is required.")
        if len(normalized_name) > 80:
            raise CampaignCombatValidationError("Condition names must stay under 80 characters.")

        normalized_duration = (duration_text or "").strip()
        if len(normalized_duration) > 120:
            raise CampaignCombatValidationError("Condition duration text must stay under 120 characters.")

        with get_db() as connection:
            _require_committed_combat_ruleset(campaign_slug, connection)
            condition = self.store.update_condition(
                campaign_slug,
                condition_id,
                name=normalized_name,
                duration_text=normalized_duration,
                commit=False,
            )
            if condition is None:
                raise CampaignCombatValidationError("That condition could not be found.")
            self.store.bump_tracker_revision(
                campaign_slug,
                updated_by_user_id=updated_by_user_id,
                commit=False,
            )
        return condition

    def mark_character_state_changed(
        self,
        campaign_slug: str,
        *,
        updated_by_user_id: int | None = None,
        commit: bool = True,
    ) -> None:
        _require_committed_combat_ruleset(campaign_slug, get_db())
        if self.store.get_tracker(campaign_slug) is not None:
            self.store.bump_tracker_revision(
                campaign_slug, updated_by_user_id=updated_by_user_id, commit=commit,
            )

    def delete_combatant(
        self,
        campaign_slug: str,
        combatant_id: int,
    ) -> CampaignCombatantRecord:
        with get_db() as connection:
            _require_committed_combat_ruleset(campaign_slug, connection)
            combatant = self.store.delete_combatant(campaign_slug, combatant_id, commit=False)
            if combatant is None:
                raise CampaignCombatValidationError("That combatant could not be found.")
            self.store.bump_tracker_revision(campaign_slug, commit=False)
        return combatant

    def clear_tracker(
        self,
        campaign_slug: str,
        *,
        updated_by_user_id: int | None = None,
    ) -> CampaignCombatTrackerRecord:
        _require_committed_combat_ruleset(campaign_slug, get_db())
        try:
            return self.store.clear_tracker(
                campaign_slug,
                updated_by_user_id=updated_by_user_id,
            )
        except CampaignCombatConflictError as exc:
            raise CampaignCombatValidationError("The combat tracker could not be cleared.") from exc

    def set_current_turn(
        self,
        campaign_slug: str,
        combatant_id: int,
        *,
        updated_by_user_id: int | None = None,
        expected_tracker_revision: int | None = None,
    ) -> CampaignCombatTrackerRecord:
        from .committed_publication import active
        if active() and not source_writer_reserved(get_db()):
            with _combat_source_write_transaction(campaign_slug):
                return self.set_current_turn(
                    campaign_slug, combatant_id, updated_by_user_id=updated_by_user_id,
                    expected_tracker_revision=expected_tracker_revision,
                )
        _require_committed_combat_ruleset(campaign_slug, get_db())
        try:
            with get_db() as connection:
                if not connection.in_transaction:
                    connection.execute("BEGIN IMMEDIATE")
                if expected_tracker_revision is None:
                    tracker = self.store.ensure_tracker(
                        campaign_slug,
                        updated_by_user_id=updated_by_user_id,
                        commit=False,
                    )
                else:
                    tracker = self.store.get_tracker(campaign_slug)
                    if tracker is None or tracker.revision != expected_tracker_revision:
                        raise CampaignCombatRevisionConflictError(
                            "Combat changed. Review the current turn before selecting a combatant.",
                        )
                combatant = self._require_combatant(campaign_slug, combatant_id)
                if tracker.current_combatant_id == combatant.id:
                    return tracker
                self._refresh_combatant_turn_resources(
                    campaign_slug,
                    combatant.id,
                    updated_by_user_id=updated_by_user_id,
                    commit=False,
                )
                updated_tracker = self.store.update_tracker(
                    campaign_slug,
                    round_number=max(1, tracker.round_number),
                    current_combatant_id=combatant.id,
                    updated_by_user_id=updated_by_user_id,
                    commit=False,
                )
                self._advance_divine_avatar_form_turn(
                    campaign_slug,
                    combatant,
                    updated_tracker,
                    updated_by_user_id=updated_by_user_id,
                )
                return updated_tracker
        except CampaignCombatRevisionConflictError:
            raise
        except CampaignCombatConflictError as exc:
            raise CampaignCombatValidationError("The current turn could not be updated.") from exc

    def advance_turn(
        self,
        campaign_slug: str,
        *,
        updated_by_user_id: int | None = None,
        displayed_order: str | None = None,
        expected_tracker_revision: int | None = None,
    ) -> CampaignCombatTrackerRecord:
        from .committed_publication import active
        if active() and not source_writer_reserved(get_db()):
            with _combat_source_write_transaction(campaign_slug):
                arguments = {"updated_by_user_id": updated_by_user_id}
                if displayed_order is not None:
                    arguments["displayed_order"] = displayed_order
                if expected_tracker_revision is not None:
                    arguments["expected_tracker_revision"] = expected_tracker_revision
                return self.advance_turn(campaign_slug, **arguments)
        _require_committed_combat_ruleset(campaign_slug, get_db())
        try:
            with get_db() as connection:
                if not connection.in_transaction:
                    connection.execute("BEGIN IMMEDIATE")
                if displayed_order is None:
                    tracker = self.store.ensure_tracker(
                        campaign_slug,
                        updated_by_user_id=updated_by_user_id,
                        commit=False,
                    )
                    if expected_tracker_revision is not None and tracker.revision != expected_tracker_revision:
                        raise CampaignCombatRevisionConflictError("Turn order changed. Review Combat before advancing.")
                    combatants = self._current_turn_order(campaign_slug)
                else:
                    from .prepared_dm_status import verify_advance
                    tracker = self.store.get_tracker(campaign_slug)
                    combatants = self.store.list_combatants(campaign_slug)
                    verify_advance(connection, campaign_slug, self, tracker, combatants, displayed_order)
                if not combatants:
                    raise CampaignCombatValidationError("Add combatants before advancing turn order.")

                current_index = next(
                    (
                        index
                        for index, combatant in enumerate(combatants)
                        if combatant.id == tracker.current_combatant_id
                    ),
                    None,
                )
                if current_index is None:
                    next_index = 0
                    next_round = max(1, tracker.round_number)
                else:
                    next_index = (current_index + 1) % len(combatants)
                    next_round = tracker.round_number + 1 if next_index == 0 else tracker.round_number

                next_combatant = combatants[next_index]
                self._refresh_combatant_turn_resources(
                    campaign_slug,
                    next_combatant.id,
                    updated_by_user_id=updated_by_user_id,
                    commit=False,
                )
                updated_tracker = self.store.update_tracker(
                    campaign_slug,
                    round_number=max(1, next_round),
                    current_combatant_id=next_combatant.id,
                    updated_by_user_id=updated_by_user_id,
                    commit=False,
                )
                self._advance_divine_avatar_form_turn(
                    campaign_slug,
                    next_combatant,
                    updated_tracker,
                    updated_by_user_id=updated_by_user_id,
                )
                return updated_tracker
        except CampaignCombatRevisionConflictError:
            raise
        except CampaignCombatConflictError as exc:
            raise CampaignCombatValidationError("The turn order could not be advanced.") from exc

    def _current_turn_order(self, campaign_slug: str) -> list[CampaignCombatantRecord]:
        """Resolve Character tie-breakers while executing the Advance command."""
        from .committed_publication import CommittedSourceConflict

        stored = self.store.list_combatants(campaign_slug)
        turn_counts = Counter(row.turn_value for row in stored)
        if not any(row.is_player_character and turn_counts[row.turn_value] > 1 for row in stored):
            return stored
        rows = []
        for row in stored:
            if row.is_player_character and row.character_slug and turn_counts[row.turn_value] > 1:
                try:
                    record = self.character_repository.get_combat_seed_character(campaign_slug, row.character_slug)
                    if record is not None:
                        authority = self.character_state_service.current_authority(record)
                        row = project_player_combatant(row, record, source_authority=authority)
                except (CommittedSourceConflict, CharacterStateConflictError, OSError, TypeError, ValueError, YAMLError):
                    # Use the historical encounter order when current source proof is unavailable.
                    pass
            rows.append(row)
        return sorted(rows, key=combat_turn_order_key)

    def _advance_divine_avatar_form_turn(
        self,
        campaign_slug: str,
        combatant: CampaignCombatantRecord,
        tracker: CampaignCombatTrackerRecord,
        *,
        updated_by_user_id: int | None,
    ) -> None:
        if not combatant.is_player_character or not combatant.character_slug:
            return

        from .committed_publication import active
        record = (self._load_current_player_character(campaign_slug, combatant.character_slug)
                  if active() else self.character_repository.get_visible_character(
                      campaign_slug, combatant.character_slug))
        if record is None:
            raise CampaignCombatValidationError(
                "The current player character could not be loaded, so the turn was not updated."
            )

        active_form = str(
            divine_avatar_forms_state_from(record.state_record.state).get("active_form") or ""
        ).strip()
        if not active_form:
            return

        prior_revision = int(record.state_record.revision)
        try:
            updated_state = self.character_state_service.update_divine_avatar_form(
                record,
                active_form,
                "advance_turn",
                expected_revision=prior_revision,
                combat_revision=int(tracker.revision),
                updated_by_user_id=updated_by_user_id,
                commit=False,
            )
        except (CharacterStateConflictError, ValueError) as exc:
            raise CampaignCombatValidationError(
                f"Divine Avatar Form turn tracking failed, so the turn was not updated: {exc}"
            ) from exc

        if (
            int(getattr(updated_state, "revision", prior_revision)) != prior_revision
            and self.session_revision_callback is not None
        ):
            self.session_revision_callback(
                campaign_slug,
                updated_by_user_id=updated_by_user_id,
                commit=False,
            )

    def _refresh_combatant_turn_resources(
        self,
        campaign_slug: str,
        combatant_id: int,
        *,
        updated_by_user_id: int | None = None,
        commit: bool = True,
    ) -> CampaignCombatantRecord:
        combatant = self._require_combatant(campaign_slug, combatant_id)
        movement_total = combatant.movement_total
        projected = None
        from .committed_publication import active
        activated = active()
        if activated and combatant.is_player_character:
            if not source_writer_reserved(get_db()) or not combatant.character_slug:
                raise CampaignCombatValidationError("Character movement source reservation is unavailable.")
            record = self._load_current_player_character(
                campaign_slug, combatant.character_slug,
            )
            if record is None:
                raise CampaignCombatValidationError("Character movement source is unavailable.")
            try:
                authority = self.character_state_service.current_authority(record)
            except ValueError as exc:
                raise CampaignCombatValidationError("Character movement source is unavailable.") from exc
            from .system_policy import is_xianxia_system
            if not is_xianxia_system(record.definition.system):
                status = authority.field_status("stats.speed") if authority is not None else None
                if (status is None or not status.is_effective
                        or MOVEMENT_VALUE_PATTERN.search(
                            str(status.effective if status.effective is not None else "")
                        ) is None):
                    raise CampaignCombatValidationError(
                        "Movement speed needs manager repair before automatic turn refill."
                    )
                movement_total = parse_combat_movement_total(status.effective)
                try:
                    projected = project_player_combatant(combatant, record, source_authority=authority)
                except CampaignCombatValidationError:
                    # Verified speed can refill movement independently of other source fields.
                    pass
        elif combatant.is_player_character and combatant.character_slug:
            try:
                record = self.character_repository.get_combat_seed_character(campaign_slug, combatant.character_slug)
                if record is not None:
                    projected = project_player_combatant(combatant, record)
                    movement_total = projected.movement_total
            except (CharacterStateConflictError, OSError, TypeError, ValueError, YAMLError):
                # Retain the last encounter-owned values for unresolved legacy records.
                pass
        return self.store.update_combatant(
            campaign_slug,
            combatant_id,
            display_name=projected.display_name if projected is not None else None,
            initiative_bonus=projected.initiative_bonus if projected is not None else None,
            dexterity_modifier=projected.dexterity_modifier if projected is not None else None,
            current_hp=projected.current_hp if projected is not None else None,
            max_hp=projected.max_hp if projected is not None else None,
            temp_hp=projected.temp_hp if projected is not None else None,
            has_action=True,
            has_bonus_action=True,
            has_reaction=True,
            movement_total=movement_total,
            movement_remaining=movement_total,
            expected_revision=combatant.revision,
            updated_by_user_id=updated_by_user_id,
            commit=commit,
        )

    def _require_combatant(self, campaign_slug: str, combatant_id: int) -> CampaignCombatantRecord:
        _require_committed_combat_ruleset(campaign_slug, get_db())
        combatant = self.store.get_combatant(campaign_slug, combatant_id)
        if combatant is None:
            raise CampaignCombatValidationError("That combatant could not be found.")
        return combatant

    def _load_current_player_character(self, campaign_slug: str, character_slug: str):
        try:
            return self.character_repository.get_combat_seed_character(
                campaign_slug, character_slug,
            )
        except (CharacterStateConflictError, ValueError) as exc:
            raise CampaignCombatValidationError(
                "Character source is unavailable. Refresh and retry."
            ) from exc

    def _build_player_character_snapshot(self, record) -> dict[str, int]:
        from .committed_publication import active
        seed = build_character_combat_snapshot(
            record,
            source_authority=(self.character_state_service.current_authority(record)
                              if active(get_db()) else None),
        )
        return {
            "initiative_bonus": int(seed["initiative_bonus"]),
            "dexterity_modifier": int(seed["dexterity_modifier"]),
            "current_hp": int(seed["current_hp"]),
            "max_hp": int(seed["max_hp"]),
            "temp_hp": int(seed["temp_hp"]),
            "movement_total": int(seed["movement_total"]),
        }

    def _parse_movement_total(self, value: Any | None) -> int:
        return parse_combat_movement_total(value)

    def _extract_dexterity_modifier(self, stats: dict[str, Any]) -> int:
        return extract_combat_dexterity_modifier(stats)

    def _parse_initiative_priority(self, value: Any | None, *, default: int) -> int:
        if value is None:
            return max(1, int(default or 1))
        normalized = str(value).strip()
        if not normalized:
            return 1
        try:
            parsed = int(normalized)
        except ValueError as exc:
            raise CampaignCombatValidationError("Priority must be a whole number.") from exc
        if parsed < 1:
            raise CampaignCombatValidationError("Priority must be 1 or higher.")
        return parsed

    def _normalize_resource_counter_seeds(
        self,
        seeds: list[object],
    ) -> list[NpcResourceCounterSeed]:
        return list(normalize_npc_resource_counter_seeds(seeds))

    def _normalize_resource_note_seeds(
        self,
        seeds: list[object],
    ) -> list[NpcResourceNoteSeed]:
        return list(normalize_npc_resource_note_seeds(seeds))

    def _parse_int(
        self,
        value: Any | None,
        *,
        label: str,
        default: int | None,
        minimum: int | None = 0,
    ) -> int:
        normalized = "" if value is None else str(value).strip()
        if not normalized:
            if default is None:
                raise CampaignCombatValidationError(f"{label} is required.")
            parsed = default
        else:
            try:
                parsed = int(normalized)
            except ValueError as exc:
                raise CampaignCombatValidationError(f"{label} must be a whole number.") from exc

        if minimum is not None and parsed < minimum:
            raise CampaignCombatValidationError(f"{label} cannot be less than {minimum}.")
        return parsed


_SETUP_FULL_CHARACTER_LIST = _capture_function_recipe(CampaignCombatService.list_available_player_characters)
_SETUP_COMBATANT_READS = tuple((name, _capture_function_recipe(vars(CampaignCombatStore)[name]))
    for name in ("list_combatants", "_map_combatant"))


def present_available_combat_character_choices(service, campaign_slug):
    """Use the narrow committed chooser for the stock Setup consumer."""
    from .committed_publication import encounter_setup_read_request

    if (encounter_setup_read_request(campaign_slug) and type(service) is CampaignCombatService
            and "list_available_player_characters" not in vars(service)
            and _function_recipe_matches(_SETUP_FULL_CHARACTER_LIST, CampaignCombatService.list_available_player_characters)
            and type(service.character_repository) is CharacterRepository
            and type(service.store) is CampaignCombatStore
            and all(name not in vars(service.store)
                    and _function_recipe_matches(recipe, vars(CampaignCombatStore).get(name))
                    for name, recipe in _SETUP_COMBATANT_READS)):
        def read_tracked_slugs():
            return {row.character_slug for row in service.store.list_combatants(campaign_slug) if row.character_slug}

        choices = service.character_repository.read_encounter_setup_choices(campaign_slug, read_tracked_slugs=read_tracked_slugs)
        if choices is not None:
            return choices
    return [
        {"slug": record.definition.character_slug, "name": record.definition.name,
         "subtitle": profile_class_level_text(record.definition.profile).strip(),
         "initiative_bonus": str(int(record.definition.stats.get("initiative_bonus") or 0))}
        for record in service.list_available_player_characters(campaign_slug)
    ]
