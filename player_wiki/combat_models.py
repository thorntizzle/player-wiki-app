from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from string import ascii_lowercase, ascii_uppercase

COMBAT_SOURCE_KIND_CHARACTER = "character"
COMBAT_SOURCE_KIND_MANUAL_NPC = "manual_npc"
COMBAT_SOURCE_KIND_DM_STATBLOCK = "dm_statblock"
COMBAT_SOURCE_KIND_SYSTEMS_MONSTER = "systems_monster"
COMBAT_SOURCE_KINDS = (
    COMBAT_SOURCE_KIND_CHARACTER,
    COMBAT_SOURCE_KIND_MANUAL_NPC,
    COMBAT_SOURCE_KIND_DM_STATBLOCK,
    COMBAT_SOURCE_KIND_SYSTEMS_MONSTER,
)
_SQLITE_NOCASE_ASCII = str.maketrans(ascii_uppercase, ascii_lowercase)


@dataclass(slots=True)
class CampaignCombatTrackerRecord:
    campaign_slug: str
    round_number: int
    current_combatant_id: int | None
    revision: int
    updated_at: datetime
    updated_by_user_id: int | None

    @classmethod
    def empty(cls, campaign_slug: str) -> CampaignCombatTrackerRecord:
        return cls(campaign_slug, 1, None, 0, datetime.min, None)


@dataclass(slots=True)
class CampaignCombatantRecord:
    id: int
    campaign_slug: str
    combatant_type: str
    character_slug: str | None
    player_detail_visible: bool
    source_kind: str
    source_ref: str
    display_name: str
    turn_value: int
    initiative_bonus: int
    dexterity_modifier: int
    initiative_priority: int
    current_hp: int
    max_hp: int
    temp_hp: int
    movement_total: int
    movement_remaining: int
    has_action: bool
    has_bonus_action: bool
    has_reaction: bool
    revision: int
    created_at: datetime
    updated_at: datetime
    created_by_user_id: int | None
    updated_by_user_id: int | None

    @property
    def is_player_character(self) -> bool:
        return self.combatant_type == "player_character"

    @property
    def is_npc(self) -> bool:
        return self.combatant_type == "npc"


def combat_turn_order_key(combatant: CampaignCombatantRecord) -> tuple[int, int, int, str, int, int]:
    # Match the stock SQLite turn order for effective rows observed in memory.
    name = combatant.display_name
    sqlite_name = name.split("\0", 1)[0].translate(_SQLITE_NOCASE_ASCII)
    return (
        -combatant.turn_value, -combatant.dexterity_modifier, combatant.initiative_priority,
        sqlite_name, len(name.encode("utf-8")), combatant.id,
    )


@dataclass(slots=True)
class CampaignCombatConditionRecord:
    id: int
    combatant_id: int
    campaign_slug: str
    name: str
    duration_text: str
    created_at: datetime
    created_by_user_id: int | None


@dataclass(slots=True)
class CampaignCombatantResourceCounterRecord:
    id: int
    combatant_id: int
    campaign_slug: str
    resource_key: str
    label: str
    current_value: int
    max_value: int
    reset_label: str
    source_label: str
    reset_kind: str
    recharge_threshold: int | None
    created_at: datetime
    updated_at: datetime
    created_by_user_id: int | None
    updated_by_user_id: int | None


@dataclass(slots=True)
class CampaignCombatantResourceNoteRecord:
    id: int
    combatant_id: int
    campaign_slug: str
    label: str
    note: str
    source_label: str
    created_at: datetime
    created_by_user_id: int | None
