from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
import json


@dataclass(frozen=True, slots=True)
class CampaignDMStatblockLibraryEntry:
    id: int
    title: str
    source_filename: str
    subsection: str
    armor_class: int | None
    max_hp: int
    speed_text: str
    initiative_bonus: int


@dataclass(slots=True)
class CampaignDMStatblockRecord:
    id: int
    campaign_slug: str
    title: str
    body_markdown: str
    source_filename: str
    subsection: str
    armor_class: int | None
    max_hp: int
    speed_text: str
    movement_total: int
    initiative_bonus: int
    created_at: datetime
    updated_at: datetime
    created_by_user_id: int | None
    updated_by_user_id: int | None

    @property
    def edit_token(self) -> str:
        content = (self.campaign_slug, self.id, self.title, self.body_markdown,
                   self.source_filename, self.subsection, self.armor_class, self.max_hp,
                   self.speed_text, self.movement_total, self.initiative_bonus)
        return sha256(json.dumps(content, ensure_ascii=False).encode("utf-8")).hexdigest()


@dataclass(slots=True)
class CampaignDMConditionDefinitionRecord:
    id: int
    campaign_slug: str
    name: str
    description_markdown: str
    created_at: datetime
    updated_at: datetime
    created_by_user_id: int | None
    updated_by_user_id: int | None

    @property
    def edit_token(self) -> str:
        content = (self.campaign_slug, self.id, self.name, self.description_markdown,
                   self.updated_at.isoformat())
        return sha256(json.dumps(content, ensure_ascii=False).encode("utf-8")).hexdigest()
