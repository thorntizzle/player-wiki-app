from __future__ import annotations

import hashlib
import errno
import json
import os
import re
import sqlite3
import stat
import time
from _sqlite3 import complete_statement as _NATIVE_COMPLETE_STATEMENT
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from types import ModuleType
from typing import Callable, Sequence

from flask import has_request_context, request

from .character_review_receipts import CHARACTER_REVIEW_RECEIPTS_V32_SQL
from .file_lock import release_posix_file_lock, try_posix_file_lock
from .sqlite_safety import (
    SQLiteMigrationStorageEvidence,
    SQLiteSnapshotEvidence,
    collect_migration_storage_evidence,
    ensure_migration_free_space,
    snapshot_sqlite_database,
)


_NATIVE_SQLITE_MODULE = sqlite3
_SQL_SPLIT_CACHE_MAX_CHARS = 262_144


BASELINE_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    email TEXT NOT NULL UNIQUE,
    display_name TEXT NOT NULL,
    is_admin INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL CHECK (status IN ('invited', 'active', 'disabled')),
    password_hash TEXT,
    auth_version INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS user_preferences (
    user_id INTEGER PRIMARY KEY,
    theme_key TEXT NOT NULL DEFAULT 'parchment',
    session_chat_order TEXT NOT NULL DEFAULT 'newest_first' CHECK (session_chat_order IN ('newest_first', 'oldest_first')),
    frontend_mode TEXT NOT NULL DEFAULT 'flask' CHECK (frontend_mode IN ('flask', 'gen2')),
    updated_at TEXT NOT NULL,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS campaign_memberships (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    campaign_slug TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('dm', 'player', 'observer')),
    status TEXT NOT NULL CHECK (status IN ('active', 'invited', 'removed')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (user_id, campaign_slug),
    FOREIGN KEY (user_id) REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS campaign_visibility_settings (
    campaign_slug TEXT NOT NULL,
    scope TEXT NOT NULL CHECK (scope IN ('campaign', 'wiki', 'systems', 'session', 'combat', 'characters', 'dm_content')),
    visibility TEXT NOT NULL CHECK (visibility IN ('public', 'players', 'dm', 'private')),
    updated_at TEXT NOT NULL,
    updated_by_user_id INTEGER,
    PRIMARY KEY (campaign_slug, scope),
    FOREIGN KEY (updated_by_user_id) REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS character_assignments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    campaign_slug TEXT NOT NULL,
    character_slug TEXT NOT NULL,
    assignment_type TEXT NOT NULL CHECK (assignment_type IN ('owner')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (campaign_slug, character_slug),
    FOREIGN KEY (user_id) REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS invite_tokens (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    token_hash TEXT NOT NULL UNIQUE,
    expires_at TEXT NOT NULL,
    used_at TEXT,
    created_by_user_id INTEGER,
    created_at TEXT NOT NULL,
    FOREIGN KEY (user_id) REFERENCES users(id),
    FOREIGN KEY (created_by_user_id) REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS password_reset_tokens (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    token_hash TEXT NOT NULL UNIQUE,
    expires_at TEXT NOT NULL,
    used_at TEXT,
    created_by_user_id INTEGER,
    created_at TEXT NOT NULL,
    FOREIGN KEY (user_id) REFERENCES users(id),
    FOREIGN KEY (created_by_user_id) REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    token_hash TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    revoked_at TEXT,
    user_agent TEXT,
    ip_address TEXT,
    FOREIGN KEY (user_id) REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS api_tokens (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    label TEXT NOT NULL,
    token_hash TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL,
    last_used_at TEXT NOT NULL,
    expires_at TEXT,
    revoked_at TEXT,
    created_by_user_id INTEGER,
    FOREIGN KEY (user_id) REFERENCES users(id),
    FOREIGN KEY (created_by_user_id) REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS auth_audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    actor_user_id INTEGER,
    target_user_id INTEGER,
    campaign_slug TEXT,
    character_slug TEXT,
    event_type TEXT NOT NULL,
    metadata_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY (actor_user_id) REFERENCES users(id),
    FOREIGN KEY (target_user_id) REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS character_state (
    campaign_slug TEXT NOT NULL,
    character_slug TEXT NOT NULL,
    revision INTEGER NOT NULL,
    state_json TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    updated_by_user_id INTEGER,
    PRIMARY KEY (campaign_slug, character_slug),
    FOREIGN KEY (updated_by_user_id) REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS campaign_sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    campaign_slug TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('active', 'closed')),
    started_at TEXT NOT NULL,
    started_by_user_id INTEGER,
    ended_at TEXT,
    ended_by_user_id INTEGER,
    FOREIGN KEY (started_by_user_id) REFERENCES users(id),
    FOREIGN KEY (ended_by_user_id) REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS campaign_session_states (
    campaign_slug TEXT PRIMARY KEY,
    revision INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL,
    updated_by_user_id INTEGER,
    FOREIGN KEY (updated_by_user_id) REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS campaign_session_articles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    campaign_slug TEXT NOT NULL,
    title TEXT NOT NULL,
    body_markdown TEXT NOT NULL,
    source_page_ref TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL CHECK (status IN ('staged', 'revealed')),
    created_at TEXT NOT NULL,
    created_by_user_id INTEGER,
    revealed_at TEXT,
    revealed_by_user_id INTEGER,
    revealed_in_session_id INTEGER,
    FOREIGN KEY (created_by_user_id) REFERENCES users(id),
    FOREIGN KEY (revealed_by_user_id) REFERENCES users(id),
    FOREIGN KEY (revealed_in_session_id) REFERENCES campaign_sessions(id)
);

CREATE TABLE IF NOT EXISTS campaign_session_article_images (
    article_id INTEGER PRIMARY KEY,
    filename TEXT NOT NULL,
    media_type TEXT NOT NULL,
    alt_text TEXT NOT NULL DEFAULT '',
    caption TEXT NOT NULL DEFAULT '',
    data_blob BLOB NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (article_id) REFERENCES campaign_session_articles(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS campaign_session_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL,
    campaign_slug TEXT NOT NULL,
    message_type TEXT NOT NULL CHECK (message_type IN ('chat', 'article_reveal', 'system')),
    body_text TEXT NOT NULL,
    recipient_scope TEXT NOT NULL DEFAULT 'global',
    recipient_user_id INTEGER,
    author_user_id INTEGER,
    author_display_name TEXT NOT NULL,
    article_id INTEGER,
    created_at TEXT NOT NULL,
    FOREIGN KEY (session_id) REFERENCES campaign_sessions(id),
    FOREIGN KEY (author_user_id) REFERENCES users(id),
    FOREIGN KEY (article_id) REFERENCES campaign_session_articles(id)
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_campaign_sessions_active
ON campaign_sessions(campaign_slug)
WHERE status = 'active';

CREATE INDEX IF NOT EXISTS idx_campaign_session_articles_campaign_status
ON campaign_session_articles(campaign_slug, status, created_at, id);

CREATE INDEX IF NOT EXISTS idx_campaign_session_messages_session
ON campaign_session_messages(session_id, created_at, id);


CREATE INDEX IF NOT EXISTS idx_api_tokens_user
ON api_tokens(user_id, created_at DESC, id DESC);

CREATE TABLE IF NOT EXISTS campaign_dm_statblocks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    campaign_slug TEXT NOT NULL,
    title TEXT NOT NULL,
    body_markdown TEXT NOT NULL,
    source_filename TEXT NOT NULL,
    subsection TEXT NOT NULL DEFAULT '',
    armor_class INTEGER,
    max_hp INTEGER NOT NULL DEFAULT 0,
    speed_text TEXT NOT NULL DEFAULT '',
    movement_total INTEGER NOT NULL DEFAULT 0,
    initiative_bonus INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    created_by_user_id INTEGER,
    updated_by_user_id INTEGER,
    FOREIGN KEY (created_by_user_id) REFERENCES users(id),
    FOREIGN KEY (updated_by_user_id) REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS campaign_dm_condition_definitions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    campaign_slug TEXT NOT NULL,
    name TEXT NOT NULL,
    description_markdown TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    created_by_user_id INTEGER,
    updated_by_user_id INTEGER,
    FOREIGN KEY (created_by_user_id) REFERENCES users(id),
    FOREIGN KEY (updated_by_user_id) REFERENCES users(id)
);

CREATE INDEX IF NOT EXISTS idx_campaign_dm_statblocks_campaign
ON campaign_dm_statblocks(campaign_slug, updated_at DESC, title, id);

CREATE INDEX IF NOT EXISTS idx_campaign_dm_condition_definitions_campaign
ON campaign_dm_condition_definitions(campaign_slug, name, id);

CREATE TABLE IF NOT EXISTS campaign_combatants (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    campaign_slug TEXT NOT NULL,
    combatant_type TEXT NOT NULL CHECK (combatant_type IN ('player_character', 'npc')),
    character_slug TEXT,
    player_detail_visible INTEGER NOT NULL DEFAULT 0,
    source_kind TEXT NOT NULL DEFAULT 'manual_npc' CHECK (source_kind IN ('character', 'manual_npc', 'dm_statblock', 'systems_monster')),
    source_ref TEXT NOT NULL DEFAULT '',
    display_name TEXT NOT NULL,
    turn_value INTEGER NOT NULL DEFAULT 0,
    initiative_bonus INTEGER NOT NULL DEFAULT 0,
    dexterity_modifier INTEGER NOT NULL DEFAULT 0,
    initiative_priority INTEGER NOT NULL DEFAULT 1,
    current_hp INTEGER NOT NULL DEFAULT 0,
    max_hp INTEGER NOT NULL DEFAULT 0,
    temp_hp INTEGER NOT NULL DEFAULT 0,
    movement_total INTEGER NOT NULL DEFAULT 0,
    movement_remaining INTEGER NOT NULL DEFAULT 0,
    has_action INTEGER NOT NULL DEFAULT 1,
    has_bonus_action INTEGER NOT NULL DEFAULT 1,
    has_reaction INTEGER NOT NULL DEFAULT 1,
    revision INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    created_by_user_id INTEGER,
    updated_by_user_id INTEGER,
    UNIQUE (campaign_slug, character_slug),
    CHECK (character_slug IS NOT NULL OR combatant_type = 'npc'),
    CHECK (character_slug IS NULL OR combatant_type = 'player_character'),
    FOREIGN KEY (created_by_user_id) REFERENCES users(id),
    FOREIGN KEY (updated_by_user_id) REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS campaign_combat_trackers (
    campaign_slug TEXT PRIMARY KEY,
    round_number INTEGER NOT NULL DEFAULT 1,
    current_combatant_id INTEGER,
    revision INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL,
    updated_by_user_id INTEGER,
    FOREIGN KEY (current_combatant_id) REFERENCES campaign_combatants(id) ON DELETE SET NULL,
    FOREIGN KEY (updated_by_user_id) REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS campaign_combat_conditions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    combatant_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    duration_text TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    created_by_user_id INTEGER,
    FOREIGN KEY (combatant_id) REFERENCES campaign_combatants(id) ON DELETE CASCADE,
    FOREIGN KEY (created_by_user_id) REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS campaign_combatant_resource_counters (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    combatant_id INTEGER NOT NULL,
    resource_key TEXT NOT NULL,
    label TEXT NOT NULL,
    current_value INTEGER NOT NULL DEFAULT 0,
    max_value INTEGER NOT NULL DEFAULT 0,
    reset_label TEXT NOT NULL DEFAULT '',
    source_label TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    created_by_user_id INTEGER,
    updated_by_user_id INTEGER,
    UNIQUE (combatant_id, resource_key),
    CHECK (current_value >= 0),
    CHECK (max_value >= 0),
    CHECK (current_value <= max_value),
    FOREIGN KEY (combatant_id) REFERENCES campaign_combatants(id) ON DELETE CASCADE,
    FOREIGN KEY (created_by_user_id) REFERENCES users(id),
    FOREIGN KEY (updated_by_user_id) REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS campaign_combatant_resource_notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    combatant_id INTEGER NOT NULL,
    label TEXT NOT NULL,
    note TEXT NOT NULL,
    source_label TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    created_by_user_id INTEGER,
    FOREIGN KEY (combatant_id) REFERENCES campaign_combatants(id) ON DELETE CASCADE,
    FOREIGN KEY (created_by_user_id) REFERENCES users(id)
);

CREATE INDEX IF NOT EXISTS idx_campaign_combatants_campaign_order
ON campaign_combatants(campaign_slug, turn_value DESC, display_name, id);

CREATE INDEX IF NOT EXISTS idx_campaign_combat_conditions_combatant
ON campaign_combat_conditions(combatant_id, created_at, id);

CREATE INDEX IF NOT EXISTS idx_campaign_combatant_resource_counters_combatant
ON campaign_combatant_resource_counters(combatant_id, resource_key, id);

CREATE INDEX IF NOT EXISTS idx_campaign_combatant_resource_notes_combatant
ON campaign_combatant_resource_notes(combatant_id, id);

CREATE TABLE IF NOT EXISTS systems_libraries (
    library_slug TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    system_code TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('active', 'disabled')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS systems_sources (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    library_slug TEXT NOT NULL,
    source_id TEXT NOT NULL,
    title TEXT NOT NULL,
    license_class TEXT NOT NULL CHECK (license_class IN ('proprietary_private', 'srd_cc', 'open_license', 'custom_campaign')),
    license_url TEXT NOT NULL DEFAULT '',
    attribution_text TEXT NOT NULL DEFAULT '',
    public_visibility_allowed INTEGER NOT NULL DEFAULT 0,
    requires_unofficial_notice INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL CHECK (status IN ('active', 'disabled')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (library_slug, source_id)
);

CREATE INDEX IF NOT EXISTS idx_systems_sources_library
ON systems_sources(library_slug, title, source_id);

CREATE TABLE IF NOT EXISTS systems_import_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    library_slug TEXT NOT NULL,
    source_id TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('started', 'completed', 'failed')),
    import_version TEXT NOT NULL DEFAULT '',
    source_path TEXT NOT NULL DEFAULT '',
    summary_json TEXT NOT NULL DEFAULT '{}',
    started_at TEXT NOT NULL,
    completed_at TEXT,
    started_by_user_id INTEGER,
    FOREIGN KEY (started_by_user_id) REFERENCES users(id)
);

CREATE INDEX IF NOT EXISTS idx_systems_import_runs_library_source
ON systems_import_runs(library_slug, source_id, started_at DESC, id DESC);

CREATE TABLE IF NOT EXISTS systems_entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    library_slug TEXT NOT NULL,
    source_id TEXT NOT NULL,
    entry_key TEXT NOT NULL,
    entry_type TEXT NOT NULL,
    slug TEXT NOT NULL,
    title TEXT NOT NULL,
    source_page TEXT NOT NULL DEFAULT '',
    source_path TEXT NOT NULL DEFAULT '',
    search_text TEXT NOT NULL DEFAULT '',
    player_safe_default INTEGER NOT NULL DEFAULT 0,
    dm_heavy INTEGER NOT NULL DEFAULT 0,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    body_json TEXT NOT NULL DEFAULT '{}',
    rendered_html TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (library_slug, entry_key),
    UNIQUE (library_slug, slug)
);

CREATE INDEX IF NOT EXISTS idx_systems_entries_source
ON systems_entries(library_slug, source_id, title, id);

CREATE INDEX IF NOT EXISTS idx_systems_entries_search
ON systems_entries(library_slug, source_id, entry_type, title, id);

CREATE TABLE IF NOT EXISTS systems_shared_entry_edit_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    campaign_slug TEXT NOT NULL,
    library_slug TEXT NOT NULL,
    source_id TEXT NOT NULL,
    entry_key TEXT NOT NULL,
    entry_slug TEXT NOT NULL,
    original_source_identity_json TEXT NOT NULL DEFAULT '{}',
    edited_fields_json TEXT NOT NULL DEFAULT '[]',
    actor_user_id INTEGER,
    audit_event_type TEXT NOT NULL,
    audit_metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    FOREIGN KEY (actor_user_id) REFERENCES users(id)
);

CREATE INDEX IF NOT EXISTS idx_systems_shared_entry_edit_events_entry
ON systems_shared_entry_edit_events(library_slug, entry_key, created_at DESC, id DESC);

CREATE TABLE IF NOT EXISTS systems_entry_links (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    library_slug TEXT NOT NULL,
    from_entry_key TEXT NOT NULL,
    to_entry_key TEXT NOT NULL,
    relation_type TEXT NOT NULL,
    UNIQUE (library_slug, from_entry_key, to_entry_key, relation_type)
);

CREATE TABLE IF NOT EXISTS campaign_system_policies (
    campaign_slug TEXT PRIMARY KEY,
    library_slug TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('active', 'disabled')),
    allow_dm_shared_core_entry_edits INTEGER NOT NULL DEFAULT 0,
    proprietary_acknowledged_at TEXT,
    proprietary_acknowledged_by_user_id INTEGER,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    updated_by_user_id INTEGER,
    FOREIGN KEY (proprietary_acknowledged_by_user_id) REFERENCES users(id),
    FOREIGN KEY (updated_by_user_id) REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS campaign_enabled_sources (
    campaign_slug TEXT NOT NULL,
    library_slug TEXT NOT NULL,
    source_id TEXT NOT NULL,
    is_enabled INTEGER NOT NULL DEFAULT 0,
    default_visibility TEXT NOT NULL CHECK (default_visibility IN ('public', 'players', 'dm', 'private')),
    updated_at TEXT NOT NULL,
    updated_by_user_id INTEGER,
    PRIMARY KEY (campaign_slug, source_id),
    FOREIGN KEY (updated_by_user_id) REFERENCES users(id)
);

CREATE INDEX IF NOT EXISTS idx_campaign_enabled_sources_campaign
ON campaign_enabled_sources(campaign_slug, library_slug, source_id);

CREATE TABLE IF NOT EXISTS campaign_entry_overrides (
    campaign_slug TEXT NOT NULL,
    library_slug TEXT NOT NULL,
    entry_key TEXT NOT NULL,
    visibility_override TEXT,
    is_enabled_override INTEGER,
    updated_at TEXT NOT NULL,
    updated_by_user_id INTEGER,
    PRIMARY KEY (campaign_slug, entry_key),
    FOREIGN KEY (updated_by_user_id) REFERENCES users(id)
);

CREATE INDEX IF NOT EXISTS idx_campaign_entry_overrides_campaign
ON campaign_entry_overrides(campaign_slug, library_slug, entry_key);

CREATE TABLE IF NOT EXISTS campaign_pages (
    campaign_slug TEXT NOT NULL,
    page_ref TEXT NOT NULL,
    route_slug TEXT NOT NULL,
    title TEXT NOT NULL,
    section TEXT NOT NULL,
    subsection TEXT NOT NULL DEFAULT '',
    page_type TEXT NOT NULL,
    display_order INTEGER NOT NULL DEFAULT 10000,
    published INTEGER NOT NULL DEFAULT 1,
    aliases_json TEXT NOT NULL DEFAULT '[]',
    summary TEXT NOT NULL DEFAULT '',
    image_path TEXT NOT NULL DEFAULT '',
    image_alt TEXT NOT NULL DEFAULT '',
    image_caption TEXT NOT NULL DEFAULT '',
    reveal_after_session INTEGER NOT NULL DEFAULT 0,
    source_ref TEXT NOT NULL DEFAULT '',
    metadata_json TEXT NOT NULL DEFAULT '{}',
    raw_link_targets_json TEXT NOT NULL DEFAULT '[]',
    searchable_text TEXT NOT NULL DEFAULT '',
    body_markdown TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (campaign_slug, page_ref),
    UNIQUE (campaign_slug, route_slug)
);

CREATE INDEX IF NOT EXISTS idx_campaign_pages_campaign_route
ON campaign_pages(campaign_slug, route_slug);

CREATE INDEX IF NOT EXISTS idx_campaign_pages_campaign_section
ON campaign_pages(campaign_slug, section, subsection, display_order, title, page_ref);

CREATE TABLE IF NOT EXISTS campaign_page_sync_state (
    campaign_slug TEXT PRIMARY KEY,
    seeded_at TEXT NOT NULL
);
"""


_PLAYER_WIKI_RECONCILIATION_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS player_wiki_reconciliation_operations (
    operation_id TEXT PRIMARY KEY
        CHECK (
            length(operation_id) = 32
            AND operation_id = lower(operation_id)
            AND operation_id NOT GLOB '*[^0-9a-f]*'
        ),
    campaign_slug TEXT NOT NULL
        CHECK (
            campaign_slug <> ''
            AND campaign_slug = trim(campaign_slug)
            AND campaign_slug = lower(campaign_slug)
            AND campaign_slug NOT GLOB '*[^a-z0-9-]*'
        ),
    page_ref TEXT NOT NULL
        CHECK (
            page_ref <> ''
            AND page_ref = trim(page_ref)
            AND page_ref NOT LIKE '/%'
            AND page_ref NOT LIKE '%/'
            AND page_ref NOT LIKE '%\\%'
            AND page_ref NOT LIKE '%//%'
            AND ('/' || page_ref || '/') NOT LIKE '%/../%'
            AND ('/' || page_ref || '/') NOT LIKE '%/./%'
        ),
    operation_kind TEXT NOT NULL
        CHECK (operation_kind IN ('create', 'update', 'unpublish', 'api_upsert')),
    primary_authority TEXT NOT NULL
        CHECK (primary_authority IN ('markdown', 'image')),
    desired_primary_ref TEXT NOT NULL
        CHECK (
            desired_primary_ref <> ''
            AND desired_primary_ref = trim(desired_primary_ref)
            AND desired_primary_ref NOT LIKE '/%'
            AND desired_primary_ref NOT LIKE '%/'
            AND desired_primary_ref NOT LIKE '%\\%'
            AND desired_primary_ref NOT LIKE '%//%'
            AND ('/' || desired_primary_ref || '/') NOT LIKE '%/../%'
            AND ('/' || desired_primary_ref || '/') NOT LIKE '%/./%'
        ),
    previous_primary_digest TEXT NOT NULL
        CHECK (
            previous_primary_digest = ''
            OR (
                length(previous_primary_digest) = 64
                AND previous_primary_digest = lower(previous_primary_digest)
                AND previous_primary_digest NOT GLOB '*[^0-9a-f]*'
            )
        ),
    desired_primary_digest TEXT NOT NULL
        CHECK (
            length(desired_primary_digest) = 64
            AND desired_primary_digest = lower(desired_primary_digest)
            AND desired_primary_digest NOT GLOB '*[^0-9a-f]*'
        ),
    previous_markdown_digest TEXT NOT NULL
        CHECK (
            previous_markdown_digest = ''
            OR (
                length(previous_markdown_digest) = 64
                AND previous_markdown_digest = lower(previous_markdown_digest)
                AND previous_markdown_digest NOT GLOB '*[^0-9a-f]*'
            )
        ),
    desired_markdown_digest TEXT NOT NULL
        CHECK (
            length(desired_markdown_digest) = 64
            AND desired_markdown_digest = lower(desired_markdown_digest)
            AND desired_markdown_digest NOT GLOB '*[^0-9a-f]*'
        ),
    desired_markdown BLOB,
    audit_event_type TEXT,
    audit_actor_user_id INTEGER,
    audit_metadata_json TEXT,
    state TEXT NOT NULL
        CHECK (state IN ('prepared', 'repository_pending', 'completed', 'aborted', 'conflict')),
    error_code TEXT NOT NULL DEFAULT ''
        CHECK (
            length(error_code) <= 80
            AND error_code = lower(error_code)
            AND error_code NOT GLOB '*[^a-z0-9_-]*'
        ),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    CHECK (
        (state IN ('prepared', 'conflict')
            AND typeof(desired_markdown) = 'blob'
            AND length(desired_markdown) > 0
            AND length(desired_markdown) <= 100663296)
        OR
        (state IN ('repository_pending', 'completed', 'aborted')
            AND desired_markdown IS NULL)
    ),
    CHECK (
        (audit_event_type IS NULL
            AND audit_actor_user_id IS NULL
            AND audit_metadata_json IS NULL)
        OR
        (audit_event_type IS NOT NULL
            AND audit_event_type <> ''
            AND length(CAST(audit_event_type AS BLOB)) <= 128
            AND audit_metadata_json IS NOT NULL
            AND length(CAST(audit_metadata_json AS BLOB)) <= 65536)
    ),
    FOREIGN KEY (audit_actor_user_id) REFERENCES users(id) ON DELETE SET NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_player_wiki_reconciliation_active_page
ON player_wiki_reconciliation_operations(campaign_slug, page_ref)
WHERE state IN ('prepared', 'repository_pending', 'conflict');

CREATE INDEX IF NOT EXISTS idx_player_wiki_reconciliation_recovery
ON player_wiki_reconciliation_operations(state, updated_at, operation_id);
"""


SCHEMA_V2_SQL = BASELINE_SCHEMA_SQL + "\n" + _PLAYER_WIKI_RECONCILIATION_SCHEMA_SQL


_PLAYER_WIKI_DELETION_RECONCILIATION_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS player_wiki_deletion_operations (
    operation_id TEXT PRIMARY KEY
        CHECK (
            length(operation_id) = 32
            AND operation_id = lower(operation_id)
            AND operation_id NOT GLOB '*[^0-9a-f]*'
        ),
    campaign_slug TEXT NOT NULL
        CHECK (
            campaign_slug <> ''
            AND campaign_slug = trim(campaign_slug)
            AND length(CAST(campaign_slug AS BLOB)) <= 128
            AND campaign_slug = lower(campaign_slug)
            AND campaign_slug NOT GLOB '*[^a-z0-9-]*'
        ),
    page_ref TEXT NOT NULL
        CHECK (
            page_ref <> ''
            AND page_ref = trim(page_ref)
            AND length(CAST(page_ref AS BLOB)) <= 2048
            AND page_ref NOT LIKE '/%'
            AND page_ref NOT LIKE '%/'
            AND page_ref NOT LIKE '%\\%'
            AND page_ref NOT LIKE '%//%'
            AND ('/' || page_ref || '/') NOT LIKE '%/../%'
            AND ('/' || page_ref || '/') NOT LIKE '%/./%'
        ),
    source_ref TEXT NOT NULL
        CHECK (
            source_ref = page_ref || '.md'
            AND length(CAST(source_ref AS BLOB)) <= 2051
        ),
    tombstone_ref TEXT NOT NULL
        CHECK (
            tombstone_ref <> ''
            AND tombstone_ref = trim(tombstone_ref)
            AND length(CAST(tombstone_ref AS BLOB)) <= 2150
            AND tombstone_ref NOT LIKE '/%'
            AND tombstone_ref NOT LIKE '%/'
            AND tombstone_ref NOT LIKE '%\\%'
            AND tombstone_ref NOT LIKE '%//%'
            AND tombstone_ref NOT LIKE '%.md'
            AND ('/' || tombstone_ref || '/') NOT LIKE '%/../%'
            AND ('/' || tombstone_ref || '/') NOT LIKE '%/./%'
        ),
    source_sha256 TEXT NOT NULL
        CHECK (
            length(source_sha256) = 64
            AND source_sha256 = lower(source_sha256)
            AND source_sha256 NOT GLOB '*[^0-9a-f]*'
        ),
    source_size INTEGER NOT NULL
        CHECK (source_size > 0 AND source_size <= 100663296),
    operation_kind TEXT NOT NULL
        CHECK (operation_kind IN ('browser_delete', 'api_delete')),
    audit_event_type TEXT,
    audit_actor_user_id INTEGER,
    audit_metadata_json TEXT,
    state TEXT NOT NULL
        CHECK (state IN ('prepared', 'repository_pending', 'conflict')),
    error_code TEXT NOT NULL DEFAULT ''
        CHECK (
            length(error_code) <= 80
            AND error_code = lower(error_code)
            AND error_code NOT GLOB '*[^a-z0-9_-]*'
        ),
    created_at TEXT NOT NULL CHECK (length(CAST(created_at AS BLOB)) BETWEEN 1 AND 64),
    updated_at TEXT NOT NULL CHECK (length(CAST(updated_at AS BLOB)) BETWEEN 1 AND 64),
    CHECK (
        (operation_kind = 'api_delete'
            AND audit_event_type IS NULL
            AND audit_actor_user_id IS NULL
            AND audit_metadata_json IS NULL)
        OR
        (operation_kind = 'browser_delete'
            AND audit_event_type IS NOT NULL
            AND audit_event_type <> ''
            AND length(CAST(audit_event_type AS BLOB)) <= 128
            AND audit_metadata_json IS NOT NULL
            AND length(CAST(audit_metadata_json AS BLOB)) <= 65536)
    ),
    FOREIGN KEY (audit_actor_user_id) REFERENCES users(id) ON DELETE SET NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_player_wiki_deletion_active_page
ON player_wiki_deletion_operations(campaign_slug, page_ref)
WHERE state IN ('prepared', 'repository_pending', 'conflict');

CREATE INDEX IF NOT EXISTS idx_player_wiki_deletion_recovery
ON player_wiki_deletion_operations(state, updated_at, operation_id);
"""


SCHEMA_V3_SQL = SCHEMA_V2_SQL + "\n" + _PLAYER_WIKI_DELETION_RECONCILIATION_SCHEMA_SQL


_CHARACTER_RECONCILIATION_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS character_reconciliation_operations (
    operation_id TEXT PRIMARY KEY
        CHECK (
            length(operation_id) = 32
            AND operation_id = lower(operation_id)
            AND operation_id NOT GLOB '*[^0-9a-f]*'
        ),
    campaign_slug TEXT NOT NULL
        CHECK (
            campaign_slug <> ''
            AND campaign_slug = trim(campaign_slug)
            AND length(CAST(campaign_slug AS BLOB)) <= 128
            AND campaign_slug = lower(campaign_slug)
            AND campaign_slug NOT GLOB '*[^a-z0-9-]*'
        ),
    character_slug TEXT NOT NULL
        CHECK (
            character_slug <> ''
            AND character_slug = trim(character_slug)
            AND length(CAST(character_slug AS BLOB)) <= 255
            AND character_slug NOT LIKE '%/%'
            AND character_slug NOT LIKE '%\\%'
            AND character_slug NOT IN ('.', '..')
        ),
    operation_kind TEXT NOT NULL
        CHECK (operation_kind IN (
            'native_create',
            'manual_import',
            'markdown_import',
            'pdf_import',
            'content_api_create'
        )),
    previous_definition_digest TEXT NOT NULL CHECK (previous_definition_digest = ''),
    desired_definition_digest TEXT NOT NULL
        CHECK (
            length(desired_definition_digest) = 64
            AND desired_definition_digest = lower(desired_definition_digest)
            AND desired_definition_digest NOT GLOB '*[^0-9a-f]*'
        ),
    previous_import_digest TEXT NOT NULL CHECK (previous_import_digest = ''),
    desired_import_digest TEXT NOT NULL
        CHECK (
            length(desired_import_digest) = 64
            AND desired_import_digest = lower(desired_import_digest)
            AND desired_import_digest NOT GLOB '*[^0-9a-f]*'
        ),
    previous_state_digest TEXT NOT NULL CHECK (previous_state_digest = ''),
    desired_state_digest TEXT NOT NULL
        CHECK (
            length(desired_state_digest) = 64
            AND desired_state_digest = lower(desired_state_digest)
            AND desired_state_digest NOT GLOB '*[^0-9a-f]*'
        ),
    desired_definition_yaml BLOB NOT NULL,
    desired_import_yaml BLOB NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('prepared', 'repository_pending', 'conflict')),
    error_code TEXT NOT NULL DEFAULT ''
        CHECK (
            length(CAST(error_code AS BLOB)) <= 80
            AND error_code = lower(error_code)
            AND error_code NOT GLOB '*[^a-z0-9_-]*'
        ),
    created_at TEXT NOT NULL CHECK (length(CAST(created_at AS BLOB)) BETWEEN 1 AND 64),
    updated_at TEXT NOT NULL CHECK (length(CAST(updated_at AS BLOB)) BETWEEN 1 AND 64),
    CHECK (
        typeof(desired_definition_yaml) = 'blob'
        AND length(desired_definition_yaml) > 0
        AND typeof(desired_import_yaml) = 'blob'
        AND length(desired_import_yaml) > 0
        AND length(desired_definition_yaml) + length(desired_import_yaml) <= 100663296
    )
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_character_reconciliation_active_character
ON character_reconciliation_operations(campaign_slug, character_slug)
WHERE state IN ('prepared', 'repository_pending', 'conflict');

CREATE INDEX IF NOT EXISTS idx_character_reconciliation_recovery
ON character_reconciliation_operations(state, updated_at, operation_id);
"""


SCHEMA_V4_SQL = SCHEMA_V3_SQL + "\n" + _CHARACTER_RECONCILIATION_SCHEMA_SQL


_CHARACTER_RECONCILIATION_UPDATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS character_reconciliation_operations (
    operation_id TEXT PRIMARY KEY
        CHECK (
            length(operation_id) = 32
            AND operation_id = lower(operation_id)
            AND operation_id NOT GLOB '*[^0-9a-f]*'
        ),
    campaign_slug TEXT NOT NULL
        CHECK (
            campaign_slug <> ''
            AND campaign_slug = trim(campaign_slug)
            AND length(CAST(campaign_slug AS BLOB)) <= 128
            AND campaign_slug = lower(campaign_slug)
            AND campaign_slug NOT GLOB '*[^a-z0-9-]*'
        ),
    character_slug TEXT NOT NULL
        CHECK (
            character_slug <> ''
            AND character_slug = trim(character_slug)
            AND length(CAST(character_slug AS BLOB)) <= 255
            AND character_slug NOT LIKE '%/%'
            AND character_slug NOT LIKE '%\\%'
            AND character_slug NOT IN ('.', '..')
        ),
    operation_kind TEXT NOT NULL
        CHECK (operation_kind IN (
            'native_create',
            'manual_import',
            'markdown_import',
            'pdf_import',
            'content_api_create',
            'interactive_update'
        )),
    previous_definition_digest TEXT NOT NULL,
    desired_definition_digest TEXT NOT NULL
        CHECK (
            length(desired_definition_digest) = 64
            AND desired_definition_digest = lower(desired_definition_digest)
            AND desired_definition_digest NOT GLOB '*[^0-9a-f]*'
        ),
    previous_import_digest TEXT NOT NULL,
    desired_import_digest TEXT NOT NULL
        CHECK (
            length(desired_import_digest) = 64
            AND desired_import_digest = lower(desired_import_digest)
            AND desired_import_digest NOT GLOB '*[^0-9a-f]*'
        ),
    previous_state_digest TEXT NOT NULL,
    desired_state_digest TEXT NOT NULL
        CHECK (
            length(desired_state_digest) = 64
            AND desired_state_digest = lower(desired_state_digest)
            AND desired_state_digest NOT GLOB '*[^0-9a-f]*'
        ),
    previous_state_revision INTEGER NOT NULL,
    desired_state_revision INTEGER NOT NULL,
    desired_definition_yaml BLOB NOT NULL,
    desired_import_yaml BLOB NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('prepared', 'repository_pending', 'conflict')),
    error_code TEXT NOT NULL DEFAULT ''
        CHECK (
            length(CAST(error_code AS BLOB)) <= 80
            AND error_code = lower(error_code)
            AND error_code NOT GLOB '*[^a-z0-9_-]*'
        ),
    created_at TEXT NOT NULL CHECK (length(CAST(created_at AS BLOB)) BETWEEN 1 AND 64),
    updated_at TEXT NOT NULL CHECK (length(CAST(updated_at AS BLOB)) BETWEEN 1 AND 64),
    CHECK (
        typeof(desired_definition_yaml) = 'blob'
        AND length(desired_definition_yaml) > 0
        AND typeof(desired_import_yaml) = 'blob'
        AND length(desired_import_yaml) > 0
        AND length(desired_definition_yaml) + length(desired_import_yaml) <= 100663296
    ),
    CHECK (
        (
            operation_kind IN (
                'native_create',
                'manual_import',
                'markdown_import',
                'pdf_import',
                'content_api_create'
            )
            AND previous_definition_digest = ''
            AND previous_import_digest = ''
            AND previous_state_digest = ''
            AND previous_state_revision = 0
            AND desired_state_revision = 1
        )
        OR
        (
            operation_kind = 'interactive_update'
            AND length(previous_definition_digest) = 64
            AND previous_definition_digest = lower(previous_definition_digest)
            AND previous_definition_digest NOT GLOB '*[^0-9a-f]*'
            AND length(previous_import_digest) = 64
            AND previous_import_digest = lower(previous_import_digest)
            AND previous_import_digest NOT GLOB '*[^0-9a-f]*'
            AND length(previous_state_digest) = 64
            AND previous_state_digest = lower(previous_state_digest)
            AND previous_state_digest NOT GLOB '*[^0-9a-f]*'
            AND previous_state_revision >= 1
            AND desired_state_revision = previous_state_revision + 1
        )
    )
);
"""


_CHARACTER_RECONCILIATION_UPDATE_INDEX_SQL = """
CREATE UNIQUE INDEX IF NOT EXISTS idx_character_reconciliation_active_character
ON character_reconciliation_operations(campaign_slug, character_slug)
WHERE state IN ('prepared', 'repository_pending', 'conflict');

CREATE INDEX IF NOT EXISTS idx_character_reconciliation_recovery
ON character_reconciliation_operations(state, updated_at, operation_id);
"""


SCHEMA_V5_SQL = (
    SCHEMA_V3_SQL
    + "\n"
    + _CHARACTER_RECONCILIATION_UPDATE_TABLE_SQL
    + "\n"
    + _CHARACTER_RECONCILIATION_UPDATE_INDEX_SQL
)


_CHARACTER_RECONCILIATION_V5_INVARIANT_SQL = """        (
            operation_kind IN (
                'native_create',
                'manual_import',
                'markdown_import',
                'pdf_import',
                'content_api_create'
            )
            AND previous_definition_digest = ''
            AND previous_import_digest = ''
            AND previous_state_digest = ''
            AND previous_state_revision = 0
            AND desired_state_revision = 1
        )
        OR
        (
            operation_kind = 'interactive_update'
            AND length(previous_definition_digest) = 64
            AND previous_definition_digest = lower(previous_definition_digest)
            AND previous_definition_digest NOT GLOB '*[^0-9a-f]*'
            AND length(previous_import_digest) = 64
            AND previous_import_digest = lower(previous_import_digest)
            AND previous_import_digest NOT GLOB '*[^0-9a-f]*'
            AND length(previous_state_digest) = 64
            AND previous_state_digest = lower(previous_state_digest)
            AND previous_state_digest NOT GLOB '*[^0-9a-f]*'
            AND previous_state_revision >= 1
            AND desired_state_revision = previous_state_revision + 1
        )"""


_CHARACTER_RECONCILIATION_V6_INVARIANT_SQL = """        (
            operation_kind IN (
                'native_create',
                'manual_import',
                'content_api_create'
            )
            AND previous_definition_digest = ''
            AND previous_import_digest = ''
            AND previous_state_digest = ''
            AND previous_state_revision = 0
            AND desired_state_revision = 1
        )
        OR
        (
            operation_kind IN ('markdown_import', 'pdf_import')
            AND (
                (
                    previous_definition_digest = ''
                    AND previous_import_digest = ''
                    AND previous_state_digest = ''
                    AND previous_state_revision = 0
                    AND desired_state_revision = 1
                )
                OR
                (
                    length(previous_definition_digest) = 64
                    AND previous_definition_digest = lower(previous_definition_digest)
                    AND previous_definition_digest NOT GLOB '*[^0-9a-f]*'
                    AND length(previous_import_digest) = 64
                    AND previous_import_digest = lower(previous_import_digest)
                    AND previous_import_digest NOT GLOB '*[^0-9a-f]*'
                    AND length(previous_state_digest) = 64
                    AND previous_state_digest = lower(previous_state_digest)
                    AND previous_state_digest NOT GLOB '*[^0-9a-f]*'
                    AND previous_state_revision >= 1
                    AND (
                        (
                            desired_state_revision = previous_state_revision
                            AND desired_state_digest = previous_state_digest
                        )
                        OR (
                            desired_state_revision = previous_state_revision + 1
                            AND desired_state_digest <> previous_state_digest
                        )
                    )
                )
            )
        )
        OR
        (
            operation_kind = 'interactive_update'
            AND length(previous_definition_digest) = 64
            AND previous_definition_digest = lower(previous_definition_digest)
            AND previous_definition_digest NOT GLOB '*[^0-9a-f]*'
            AND length(previous_import_digest) = 64
            AND previous_import_digest = lower(previous_import_digest)
            AND previous_import_digest NOT GLOB '*[^0-9a-f]*'
            AND length(previous_state_digest) = 64
            AND previous_state_digest = lower(previous_state_digest)
            AND previous_state_digest NOT GLOB '*[^0-9a-f]*'
            AND previous_state_revision >= 1
            AND desired_state_revision = previous_state_revision + 1
        )"""


_CHARACTER_RECONCILIATION_REIMPORT_TABLE_SQL = (
    _CHARACTER_RECONCILIATION_UPDATE_TABLE_SQL.replace(
        _CHARACTER_RECONCILIATION_V5_INVARIANT_SQL,
        _CHARACTER_RECONCILIATION_V6_INVARIANT_SQL,
    )
)


SCHEMA_V6_SQL = (
    SCHEMA_V3_SQL
    + "\n"
    + _CHARACTER_RECONCILIATION_REIMPORT_TABLE_SQL
    + "\n"
    + _CHARACTER_RECONCILIATION_UPDATE_INDEX_SQL
)


_CHARACTER_RECONCILIATION_V7_INVARIANT_SQL = (
    _CHARACTER_RECONCILIATION_V6_INVARIANT_SQL.replace(
        """        OR
        (
            operation_kind = 'interactive_update'""",
        """        OR
        (
            operation_kind = 'content_api_update'
            AND length(previous_definition_digest) = 64
            AND previous_definition_digest = lower(previous_definition_digest)
            AND previous_definition_digest NOT GLOB '*[^0-9a-f]*'
            AND length(previous_import_digest) = 64
            AND previous_import_digest = lower(previous_import_digest)
            AND previous_import_digest NOT GLOB '*[^0-9a-f]*'
            AND length(previous_state_digest) = 64
            AND previous_state_digest = lower(previous_state_digest)
            AND previous_state_digest NOT GLOB '*[^0-9a-f]*'
            AND previous_state_revision >= 1
            AND (
                (
                    desired_state_revision = previous_state_revision
                    AND desired_state_digest = previous_state_digest
                )
                OR (
                    desired_state_revision = previous_state_revision + 1
                    AND desired_state_digest <> previous_state_digest
                )
            )
        )
        OR
        (
            operation_kind = 'interactive_update'""",
    )
)


_CHARACTER_RECONCILIATION_CONTENT_API_UPDATE_TABLE_SQL = (
    _CHARACTER_RECONCILIATION_REIMPORT_TABLE_SQL.replace(
        """            'content_api_create',
            'interactive_update'""",
        """            'content_api_create',
            'interactive_update',
            'content_api_update'""",
    ).replace(
        _CHARACTER_RECONCILIATION_V6_INVARIANT_SQL,
        _CHARACTER_RECONCILIATION_V7_INVARIANT_SQL,
    )
)


SCHEMA_V7_SQL = (
    SCHEMA_V3_SQL
    + "\n"
    + _CHARACTER_RECONCILIATION_CONTENT_API_UPDATE_TABLE_SQL
    + "\n"
    + _CHARACTER_RECONCILIATION_UPDATE_INDEX_SQL
)


_CHARACTER_RECONCILIATION_V8_INVARIANT_SQL = (
    _CHARACTER_RECONCILIATION_V7_INVARIANT_SQL.replace(
        """        OR
        (
            operation_kind = 'interactive_update'""",
        """        OR
        (
            operation_kind IN ('portrait_upsert', 'portrait_remove')
            AND length(previous_definition_digest) = 64
            AND previous_definition_digest = lower(previous_definition_digest)
            AND previous_definition_digest NOT GLOB '*[^0-9a-f]*'
            AND length(previous_import_digest) = 64
            AND previous_import_digest = lower(previous_import_digest)
            AND previous_import_digest NOT GLOB '*[^0-9a-f]*'
            AND length(previous_state_digest) = 64
            AND previous_state_digest = lower(previous_state_digest)
            AND previous_state_digest NOT GLOB '*[^0-9a-f]*'
            AND previous_state_revision >= 1
            AND desired_state_revision = previous_state_revision + 1
            AND desired_state_digest <> previous_state_digest
        )
        OR
        (
            operation_kind = 'interactive_update'""",
    )
)


_CHARACTER_RECONCILIATION_PORTRAIT_ASSET_COLUMNS_SQL = """    previous_asset_ref TEXT NOT NULL DEFAULT ''
        CHECK (length(CAST(previous_asset_ref AS BLOB)) <= 512),
    desired_asset_ref TEXT NOT NULL DEFAULT ''
        CHECK (length(CAST(desired_asset_ref AS BLOB)) <= 512),
    previous_asset_digest TEXT NOT NULL DEFAULT ''
        CHECK (
            previous_asset_digest = ''
            OR (
                length(previous_asset_digest) = 64
                AND previous_asset_digest = lower(previous_asset_digest)
                AND previous_asset_digest NOT GLOB '*[^0-9a-f]*'
            )
        ),
    desired_asset_digest TEXT NOT NULL DEFAULT ''
        CHECK (
            desired_asset_digest = ''
            OR (
                length(desired_asset_digest) = 64
                AND desired_asset_digest = lower(desired_asset_digest)
                AND desired_asset_digest NOT GLOB '*[^0-9a-f]*'
            )
        ),
    desired_asset_bytes BLOB NOT NULL DEFAULT X'',"""


_CHARACTER_RECONCILIATION_V8_ASSET_INVARIANT_SQL = """    CHECK (
        (
            operation_kind NOT IN ('portrait_upsert', 'portrait_remove')
            AND previous_asset_ref = ''
            AND desired_asset_ref = ''
            AND previous_asset_digest = ''
            AND desired_asset_digest = ''
            AND length(desired_asset_bytes) = 0
        )
        OR (
            operation_kind = 'portrait_upsert'
            AND desired_asset_ref <> ''
            AND desired_asset_ref = trim(desired_asset_ref)
            AND desired_asset_ref NOT LIKE '%\\%'
            AND length(desired_asset_digest) = 64
            AND typeof(desired_asset_bytes) = 'blob'
            AND length(desired_asset_bytes) BETWEEN 1 AND 8388608
            AND (
                (
                    previous_asset_ref = ''
                    AND previous_asset_digest = ''
                )
                OR (
                    previous_asset_ref <> ''
                    AND previous_asset_ref = trim(previous_asset_ref)
                    AND previous_asset_ref NOT LIKE '%\\%'
                    AND length(previous_asset_digest) = 64
                )
            )
        )
        OR (
            operation_kind = 'portrait_remove'
            AND previous_asset_ref <> ''
            AND previous_asset_ref = trim(previous_asset_ref)
            AND previous_asset_ref NOT LIKE '%\\%'
            AND length(previous_asset_digest) = 64
            AND desired_asset_ref = ''
            AND desired_asset_digest = ''
            AND typeof(desired_asset_bytes) = 'blob'
            AND length(desired_asset_bytes) = 0
        )
    )"""


_CHARACTER_RECONCILIATION_PORTRAIT_TABLE_SQL = (
    _CHARACTER_RECONCILIATION_CONTENT_API_UPDATE_TABLE_SQL.replace(
        """            'interactive_update',
            'content_api_update'""",
        """            'interactive_update',
            'content_api_update',
            'portrait_upsert',
            'portrait_remove'""",
    )
    .replace(
        "    desired_import_yaml BLOB NOT NULL,",
        "    desired_import_yaml BLOB NOT NULL,\n"
        + _CHARACTER_RECONCILIATION_PORTRAIT_ASSET_COLUMNS_SQL,
    )
    .replace(
        """        AND length(desired_definition_yaml) + length(desired_import_yaml) <= 100663296
    ),""",
        """        AND typeof(desired_asset_bytes) = 'blob'
        AND length(desired_definition_yaml) + length(desired_import_yaml)
            + length(desired_asset_bytes) <= 100663296
    ),""",
    )
    .replace(
        _CHARACTER_RECONCILIATION_V7_INVARIANT_SQL,
        _CHARACTER_RECONCILIATION_V8_INVARIANT_SQL,
    )
    .replace(
        "\n);\n",
        ",\n" + _CHARACTER_RECONCILIATION_V8_ASSET_INVARIANT_SQL + "\n);\n",
        1,
    )
)


SCHEMA_V8_SQL = (
    SCHEMA_V3_SQL
    + "\n"
    + _CHARACTER_RECONCILIATION_PORTRAIT_TABLE_SQL
    + "\n"
    + _CHARACTER_RECONCILIATION_UPDATE_INDEX_SQL
)


_CHARACTER_DELETION_RECONCILIATION_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS character_deletion_operations (
    operation_id TEXT PRIMARY KEY
        CHECK (length(operation_id) = 32 AND operation_id = lower(operation_id)
            AND operation_id NOT GLOB '*[^0-9a-f]*'),
    campaign_slug TEXT NOT NULL
        CHECK (campaign_slug <> '' AND campaign_slug = trim(campaign_slug)
            AND length(CAST(campaign_slug AS BLOB)) <= 128
            AND campaign_slug = lower(campaign_slug)
            AND campaign_slug NOT GLOB '*[^a-z0-9-]*'),
    character_slug TEXT NOT NULL
        CHECK (character_slug <> '' AND character_slug = trim(character_slug)
            AND length(CAST(character_slug AS BLOB)) <= 255
            AND character_slug NOT LIKE '%/%' AND character_slug NOT LIKE '%\\%'
            AND character_slug NOT IN ('.', '..')),
    operation_kind TEXT NOT NULL
        CHECK (operation_kind IN ('character_controls', 'character_controls_api', 'content_api')),
    definition_present INTEGER NOT NULL CHECK (definition_present IN (0, 1)),
    definition_digest TEXT NOT NULL,
    definition_size INTEGER NOT NULL,
    definition_tombstone_name TEXT NOT NULL,
    import_present INTEGER NOT NULL CHECK (import_present IN (0, 1)),
    import_digest TEXT NOT NULL,
    import_size INTEGER NOT NULL,
    import_tombstone_name TEXT NOT NULL,
    asset_present INTEGER NOT NULL CHECK (asset_present IN (0, 1)),
    asset_ref TEXT NOT NULL CHECK (length(CAST(asset_ref AS BLOB)) <= 512),
    asset_digest TEXT NOT NULL,
    asset_size INTEGER NOT NULL,
    asset_tombstone_name TEXT NOT NULL,
    previous_state_present INTEGER NOT NULL CHECK (previous_state_present IN (0, 1)),
    previous_state_revision INTEGER NOT NULL,
    previous_state_digest TEXT NOT NULL,
    previous_assignment_present INTEGER NOT NULL CHECK (previous_assignment_present IN (0, 1)),
    previous_assignment_digest TEXT NOT NULL,
    deleted_files INTEGER NOT NULL CHECK (deleted_files IN (0, 1)),
    deleted_state INTEGER NOT NULL CHECK (deleted_state IN (0, 1)),
    deleted_assignment INTEGER NOT NULL CHECK (deleted_assignment IN (0, 1)),
    deleted_assets INTEGER NOT NULL CHECK (deleted_assets IN (0, 1)),
    audit_event_type TEXT,
    audit_actor_user_id INTEGER,
    audit_target_user_id INTEGER,
    audit_metadata_json TEXT,
    state TEXT NOT NULL CHECK (state IN ('prepared', 'repository_pending', 'conflict')),
    error_code TEXT NOT NULL DEFAULT ''
        CHECK (length(CAST(error_code AS BLOB)) <= 80 AND error_code = lower(error_code)
            AND error_code NOT GLOB '*[^a-z0-9_-]*'),
    created_at TEXT NOT NULL CHECK (length(CAST(created_at AS BLOB)) BETWEEN 1 AND 64),
    updated_at TEXT NOT NULL CHECK (length(CAST(updated_at AS BLOB)) BETWEEN 1 AND 64),
    CHECK (
        (definition_present = 0 AND definition_digest = '' AND definition_size = 0
            AND definition_tombstone_name = '')
        OR
        (definition_present = 1 AND length(definition_digest) = 64
            AND definition_digest = lower(definition_digest)
            AND definition_digest NOT GLOB '*[^0-9a-f]*'
            AND definition_size BETWEEN 1 AND 100663296
            AND definition_tombstone_name =
                '.character-delete-' || operation_id || '-definition.tombstone')
    ),
    CHECK (
        (import_present = 0 AND import_digest = '' AND import_size = 0
            AND import_tombstone_name = '')
        OR
        (import_present = 1 AND length(import_digest) = 64
            AND import_digest = lower(import_digest)
            AND import_digest NOT GLOB '*[^0-9a-f]*'
            AND import_size BETWEEN 1 AND 100663296
            AND import_tombstone_name =
                '.character-delete-' || operation_id || '-import.tombstone')
    ),
    CHECK (
        (asset_present = 0 AND asset_ref = '' AND asset_digest = ''
            AND asset_size = 0 AND asset_tombstone_name = '')
        OR
        (asset_present = 1 AND asset_ref <> '' AND asset_ref = trim(asset_ref)
            AND asset_ref NOT LIKE '%\\%' AND length(asset_digest) = 64
            AND asset_digest = lower(asset_digest)
            AND asset_digest NOT GLOB '*[^0-9a-f]*'
            AND asset_size BETWEEN 1 AND 8388608
            AND asset_tombstone_name =
                '.character-delete-' || operation_id || '-asset.tombstone')
    ),
    CHECK (
        (previous_state_present = 0 AND previous_state_revision = 0
            AND previous_state_digest = '')
        OR
        (previous_state_present = 1 AND previous_state_revision >= 1
            AND length(previous_state_digest) = 64
            AND previous_state_digest = lower(previous_state_digest)
            AND previous_state_digest NOT GLOB '*[^0-9a-f]*')
    ),
    CHECK (
        (previous_assignment_present = 0 AND previous_assignment_digest = '')
        OR
        (previous_assignment_present = 1 AND length(previous_assignment_digest) = 64
            AND previous_assignment_digest = lower(previous_assignment_digest)
            AND previous_assignment_digest NOT GLOB '*[^0-9a-f]*')
    ),
    CHECK (deleted_files = CASE WHEN definition_present = 1 OR import_present = 1 THEN 1 ELSE 0 END),
    CHECK (deleted_state = previous_state_present),
    CHECK (deleted_assignment = previous_assignment_present),
    CHECK (deleted_assets = asset_present),
    CHECK (
        definition_present = 1 OR import_present = 1 OR asset_present = 1
        OR previous_state_present = 1 OR previous_assignment_present = 1
    ),
    CHECK (
        (operation_kind = 'content_api' AND audit_event_type IS NULL
            AND audit_actor_user_id IS NULL AND audit_target_user_id IS NULL
            AND audit_metadata_json IS NULL)
        OR
        (operation_kind IN ('character_controls', 'character_controls_api')
            AND audit_event_type = 'character_deleted'
            AND audit_metadata_json IS NOT NULL
            AND length(CAST(audit_metadata_json AS BLOB)) <= 65536)
    ),
    FOREIGN KEY (audit_actor_user_id) REFERENCES users(id) ON DELETE SET NULL,
    FOREIGN KEY (audit_target_user_id) REFERENCES users(id) ON DELETE SET NULL
);

"""


_CHARACTER_DELETION_ACTIVE_INDEX_SQL = """
CREATE UNIQUE INDEX IF NOT EXISTS idx_character_deletion_active_character
ON character_deletion_operations(campaign_slug, character_slug)
WHERE state IN ('prepared', 'repository_pending', 'conflict')
"""


_CHARACTER_DELETION_RECOVERY_INDEX_SQL = """
CREATE INDEX IF NOT EXISTS idx_character_deletion_recovery
ON character_deletion_operations(state, updated_at, operation_id)
"""


SCHEMA_V9_SQL = (
    SCHEMA_V8_SQL
    + "\n"
    + _CHARACTER_DELETION_RECONCILIATION_SCHEMA_SQL
    + "\n"
    + _CHARACTER_DELETION_ACTIVE_INDEX_SQL
    + ";\n"
    + _CHARACTER_DELETION_RECOVERY_INDEX_SQL
    + ";\n"
)


_CAMPAIGN_ENCOUNTER_PRESET_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS campaign_encounter_presets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    campaign_slug TEXT NOT NULL
        CHECK (campaign_slug <> '' AND campaign_slug = trim(campaign_slug)
            AND length(CAST(campaign_slug AS BLOB)) <= 128
            AND campaign_slug = lower(campaign_slug)
            AND campaign_slug NOT GLOB '*[^a-z0-9-]*'
            AND campaign_slug NOT GLOB '-*'
            AND campaign_slug NOT GLOB '*-'
            AND campaign_slug NOT LIKE '%--%'),
    name TEXT NOT NULL
        CHECK (name <> '' AND name = trim(name)
            AND length(CAST(name AS BLOB)) <= 320),
    name_key TEXT NOT NULL
        CHECK (name_key <> '' AND name_key = trim(name_key)
            AND length(CAST(name_key AS BLOB)) <= 512),
    revision INTEGER NOT NULL DEFAULT 1 CHECK (revision >= 1),
    created_at TEXT NOT NULL
        CHECK (length(CAST(created_at AS BLOB)) BETWEEN 1 AND 64),
    updated_at TEXT NOT NULL
        CHECK (length(CAST(updated_at AS BLOB)) BETWEEN 1 AND 64),
    created_by_user_id INTEGER,
    updated_by_user_id INTEGER,
    UNIQUE (campaign_slug, id),
    UNIQUE (campaign_slug, name_key),
    FOREIGN KEY (created_by_user_id) REFERENCES users(id) ON DELETE SET NULL,
    FOREIGN KEY (updated_by_user_id) REFERENCES users(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS campaign_encounter_preset_entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    campaign_slug TEXT NOT NULL
        CHECK (campaign_slug <> '' AND campaign_slug = trim(campaign_slug)
            AND length(CAST(campaign_slug AS BLOB)) <= 128
            AND campaign_slug = lower(campaign_slug)
            AND campaign_slug NOT GLOB '*[^a-z0-9-]*'
            AND campaign_slug NOT GLOB '-*'
            AND campaign_slug NOT GLOB '*-'
            AND campaign_slug NOT LIKE '%--%'),
    preset_id INTEGER NOT NULL,
    position INTEGER NOT NULL CHECK (position >= 0),
    source_kind TEXT NOT NULL
        CHECK (source_kind IN ('character', 'manual_npc', 'dm_statblock', 'systems_monster')),
    source_ref TEXT NOT NULL DEFAULT ''
        CHECK (source_ref = trim(source_ref)
            AND length(CAST(source_ref AS BLOB)) <= 512),
    source_version TEXT
        CHECK (source_version IS NULL OR (
            source_version <> '' AND source_version = trim(source_version)
            AND length(CAST(source_version AS BLOB)) <= 512)),
    version_scheme TEXT
        CHECK (version_scheme IS NULL OR (
            version_scheme <> '' AND version_scheme = trim(version_scheme)
            AND length(CAST(version_scheme AS BLOB)) <= 128)),
    quantity INTEGER NOT NULL DEFAULT 1 CHECK (quantity >= 1),
    turn_value INTEGER,
    initiative_priority INTEGER NOT NULL DEFAULT 1 CHECK (initiative_priority >= 1),
    custom_name TEXT NOT NULL DEFAULT ''
        CHECK (custom_name = trim(custom_name)
            AND length(CAST(custom_name AS BLOB)) <= 320),
    initiative_bonus INTEGER,
    dexterity_modifier INTEGER,
    max_hp INTEGER CHECK (max_hp IS NULL OR max_hp >= 0),
    movement_total INTEGER CHECK (movement_total IS NULL OR movement_total >= 0),
    created_at TEXT NOT NULL
        CHECK (length(CAST(created_at AS BLOB)) BETWEEN 1 AND 64),
    updated_at TEXT NOT NULL
        CHECK (length(CAST(updated_at AS BLOB)) BETWEEN 1 AND 64),
    created_by_user_id INTEGER,
    updated_by_user_id INTEGER,
    UNIQUE (campaign_slug, preset_id, position),
    CHECK ((source_version IS NULL) = (version_scheme IS NULL)),
    CHECK (
        (
            source_kind = 'manual_npc'
            AND source_ref = ''
            AND source_version IS NULL
            AND version_scheme IS NULL
            AND custom_name <> ''
            AND initiative_bonus IS NOT NULL
            AND dexterity_modifier IS NOT NULL
            AND max_hp IS NOT NULL
            AND movement_total IS NOT NULL
        )
        OR
        (
            source_kind IN ('character', 'dm_statblock', 'systems_monster')
            AND source_ref <> ''
            AND custom_name = ''
            AND initiative_bonus IS NULL
            AND dexterity_modifier IS NULL
            AND max_hp IS NULL
            AND movement_total IS NULL
        )
    ),
    FOREIGN KEY (campaign_slug, preset_id)
        REFERENCES campaign_encounter_presets(campaign_slug, id) ON DELETE CASCADE,
    FOREIGN KEY (created_by_user_id) REFERENCES users(id) ON DELETE SET NULL,
    FOREIGN KEY (updated_by_user_id) REFERENCES users(id) ON DELETE SET NULL
);

CREATE INDEX IF NOT EXISTS idx_campaign_encounter_preset_entries_source
ON campaign_encounter_preset_entries(campaign_slug, source_kind, source_ref, id);
"""


SCHEMA_V10_SQL = SCHEMA_V9_SQL + "\n" + _CAMPAIGN_ENCOUNTER_PRESET_SCHEMA_SQL


_CHARACTER_RECONCILIATION_V11_INVARIANT_SQL = (
    _CHARACTER_RECONCILIATION_V8_INVARIANT_SQL.replace(
        """        OR
        (
            operation_kind = 'interactive_update'""",
        """        OR
        (
            operation_kind = 'character_update_apply'
            AND length(previous_definition_digest) = 64
            AND previous_definition_digest = lower(previous_definition_digest)
            AND previous_definition_digest NOT GLOB '*[^0-9a-f]*'
            AND length(previous_import_digest) = 64
            AND previous_import_digest = lower(previous_import_digest)
            AND previous_import_digest NOT GLOB '*[^0-9a-f]*'
            AND length(previous_state_digest) = 64
            AND previous_state_digest = lower(previous_state_digest)
            AND previous_state_digest NOT GLOB '*[^0-9a-f]*'
            AND previous_state_revision >= 1
            AND (
                (
                    desired_state_revision = previous_state_revision
                    AND desired_state_digest = previous_state_digest
                )
                OR (
                    desired_state_revision = previous_state_revision + 1
                    AND desired_state_digest <> previous_state_digest
                )
            )
        )
        OR
        (
            operation_kind = 'interactive_update'""",
    )
)


_CHARACTER_UPDATE_APPLY_AUDIT_COLUMNS_SQL = """    audit_event_type TEXT,
    audit_actor_user_id INTEGER,
    audit_target_user_id INTEGER,
    audit_metadata_json TEXT,"""


_CHARACTER_UPDATE_APPLY_AUDIT_INVARIANT_SQL = """    CHECK (
        (
            operation_kind <> 'character_update_apply'
            AND audit_event_type IS NULL
            AND audit_actor_user_id IS NULL
            AND audit_target_user_id IS NULL
            AND audit_metadata_json IS NULL
        )
        OR (
            operation_kind = 'character_update_apply'
            AND audit_event_type IS NOT NULL
            AND audit_event_type = 'character_update_applied'
            AND audit_metadata_json IS NOT NULL
            AND length(CAST(audit_metadata_json AS BLOB)) BETWEEN 2 AND 65536
        )
    ),
    FOREIGN KEY (audit_actor_user_id) REFERENCES users(id) ON DELETE SET NULL,
    FOREIGN KEY (audit_target_user_id) REFERENCES users(id) ON DELETE SET NULL"""


_CHARACTER_RECONCILIATION_UPDATE_APPLY_TABLE_SQL = (
    _CHARACTER_RECONCILIATION_PORTRAIT_TABLE_SQL.replace(
        """            'portrait_upsert',
            'portrait_remove'""",
        """            'portrait_upsert',
            'portrait_remove',
            'character_update_apply'""",
    )
    .replace(
        "    desired_asset_bytes BLOB NOT NULL DEFAULT X'',",
        "    desired_asset_bytes BLOB NOT NULL DEFAULT X'',\n"
        + _CHARACTER_UPDATE_APPLY_AUDIT_COLUMNS_SQL,
    )
    .replace(
        _CHARACTER_RECONCILIATION_V8_INVARIANT_SQL,
        _CHARACTER_RECONCILIATION_V11_INVARIANT_SQL,
    )
    .replace(
        "\n);\n",
        ",\n" + _CHARACTER_UPDATE_APPLY_AUDIT_INVARIANT_SQL + "\n);\n",
        1,
    )
)


SCHEMA_V11_SQL = SCHEMA_V10_SQL.replace(
    _CHARACTER_RECONCILIATION_PORTRAIT_TABLE_SQL,
    _CHARACTER_RECONCILIATION_UPDATE_APPLY_TABLE_SQL,
)


_NPC_RESOURCE_COUNTER_V11_TABLE_SQL = """CREATE TABLE IF NOT EXISTS campaign_combatant_resource_counters (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    combatant_id INTEGER NOT NULL,
    resource_key TEXT NOT NULL,
    label TEXT NOT NULL,
    current_value INTEGER NOT NULL DEFAULT 0,
    max_value INTEGER NOT NULL DEFAULT 0,
    reset_label TEXT NOT NULL DEFAULT '',
    source_label TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    created_by_user_id INTEGER,
    updated_by_user_id INTEGER,
    UNIQUE (combatant_id, resource_key),
    CHECK (current_value >= 0),
    CHECK (max_value >= 0),
    CHECK (current_value <= max_value),
    FOREIGN KEY (combatant_id) REFERENCES campaign_combatants(id) ON DELETE CASCADE,
    FOREIGN KEY (created_by_user_id) REFERENCES users(id),
    FOREIGN KEY (updated_by_user_id) REFERENCES users(id)
);"""


_NPC_RESOURCE_COUNTER_V12_TABLE_SQL = """CREATE TABLE IF NOT EXISTS campaign_combatant_resource_counters (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    combatant_id INTEGER NOT NULL,
    resource_key TEXT NOT NULL,
    label TEXT NOT NULL,
    current_value INTEGER NOT NULL DEFAULT 0,
    max_value INTEGER NOT NULL DEFAULT 0,
    reset_label TEXT NOT NULL DEFAULT '',
    source_label TEXT NOT NULL DEFAULT '',
    reset_kind TEXT NOT NULL DEFAULT 'source'
        CHECK (reset_kind IN ('source', 'daily', 'recharge_d6')),
    recharge_threshold INTEGER,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    created_by_user_id INTEGER,
    updated_by_user_id INTEGER,
    UNIQUE (combatant_id, resource_key),
    CHECK (current_value >= 0),
    CHECK (max_value >= 0),
    CHECK (current_value <= max_value),
    CHECK (
        (reset_kind = 'recharge_d6' AND recharge_threshold IS NOT NULL
            AND recharge_threshold BETWEEN 2 AND 6)
        OR
        (reset_kind IN ('source', 'daily') AND recharge_threshold IS NULL)
    ),
    FOREIGN KEY (combatant_id) REFERENCES campaign_combatants(id) ON DELETE CASCADE,
    FOREIGN KEY (created_by_user_id) REFERENCES users(id),
    FOREIGN KEY (updated_by_user_id) REFERENCES users(id)
);"""


SCHEMA_V12_SQL = SCHEMA_V11_SQL.replace(
    _NPC_RESOURCE_COUNTER_V11_TABLE_SQL,
    _NPC_RESOURCE_COUNTER_V12_TABLE_SQL,
)


_CAMPAIGN_SESSION_CLOSEOUT_SCHEMA_SQL = """
CREATE UNIQUE INDEX IF NOT EXISTS idx_campaign_sessions_campaign_id
ON campaign_sessions(campaign_slug, id);

CREATE TABLE IF NOT EXISTS campaign_session_closeouts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    campaign_slug TEXT NOT NULL,
    session_id INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'open'
        CHECK (status IN ('open', 'completed')),
    revision INTEGER NOT NULL DEFAULT 1 CHECK (revision >= 1),
    created_at TEXT NOT NULL,
    created_by_user_id INTEGER,
    updated_at TEXT NOT NULL,
    updated_by_user_id INTEGER,
    completed_at TEXT,
    completed_by_user_id INTEGER,
    UNIQUE (campaign_slug, session_id),
    UNIQUE (campaign_slug, id),
    CHECK (
        (status = 'open' AND completed_at IS NULL AND completed_by_user_id IS NULL)
        OR
        (status = 'completed' AND completed_at IS NOT NULL)
    ),
    FOREIGN KEY (campaign_slug, session_id)
        REFERENCES campaign_sessions(campaign_slug, id) ON DELETE RESTRICT,
    FOREIGN KEY (created_by_user_id) REFERENCES users(id) ON DELETE SET NULL,
    FOREIGN KEY (updated_by_user_id) REFERENCES users(id) ON DELETE SET NULL,
    FOREIGN KEY (completed_by_user_id) REFERENCES users(id) ON DELETE SET NULL
);

CREATE INDEX IF NOT EXISTS idx_campaign_session_closeouts_campaign_status
ON campaign_session_closeouts(campaign_slug, status, updated_at, id);

CREATE TABLE IF NOT EXISTS campaign_session_closeout_items (
    closeout_id INTEGER NOT NULL,
    campaign_slug TEXT NOT NULL,
    item_key TEXT NOT NULL CHECK (item_key IN (
        'table_notes',
        'character_rests',
        'rewards_and_boons',
        'encounter_disposition',
        'session_article_publication',
        'external_archive'
    )),
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN (
        'pending', 'complete', 'not_applicable', 'table_managed'
    )),
    note TEXT NOT NULL DEFAULT '' CHECK (
        instr(note, char(0)) = 0
        AND length(note) <= 500
        AND length(CAST(note AS BLOB)) <= 2000
    ),
    PRIMARY KEY (closeout_id, item_key),
    FOREIGN KEY (campaign_slug, closeout_id)
        REFERENCES campaign_session_closeouts(campaign_slug, id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_campaign_session_closeout_items_campaign
ON campaign_session_closeout_items(campaign_slug, closeout_id, item_key);
"""


SCHEMA_V13_SQL = SCHEMA_V12_SQL + "\n" + _CAMPAIGN_SESSION_CLOSEOUT_SCHEMA_SQL

SYSTEMS_REVISION_TABLES = (
    "systems_libraries", "systems_sources", "systems_entries", "systems_entry_links",
    "campaign_system_policies", "campaign_enabled_sources", "campaign_entry_overrides",
)
_SYSTEMS_REVISION_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS systems_revision (
    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
    token TEXT NOT NULL CHECK (length(token) = 64)
);
INSERT OR IGNORE INTO systems_revision(singleton, token) VALUES (1, lower(hex(randomblob(32))));
""" + "\n".join(
    f"""CREATE TRIGGER IF NOT EXISTS {table}_revision_{operation.lower()}
    AFTER {operation} ON {table}
    BEGIN
        UPDATE systems_revision SET token = lower(hex(randomblob(32))) WHERE singleton = 1;
    END;"""
    for table in SYSTEMS_REVISION_TABLES
    for operation in ("INSERT", "UPDATE", "DELETE")
)
SCHEMA_V14_SQL = SCHEMA_V13_SQL + "\n" + _SYSTEMS_REVISION_SCHEMA_SQL
_COMMITTED_SOURCE_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS committed_source_generations (
    campaign_slug TEXT NOT NULL,
    object_kind TEXT NOT NULL CHECK (object_kind IN ('config', 'character', 'page')),
    object_ref TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK (revision > 0),
    system_code TEXT NOT NULL,
    primary_bytes BLOB,
    secondary_bytes BLOB,
    primary_sha256 TEXT,
    secondary_sha256 TEXT,
    tombstone INTEGER NOT NULL DEFAULT 0 CHECK (tombstone IN (0, 1)),
    actor_user_id INTEGER,
    reason TEXT NOT NULL CHECK (reason IN ('legacy_admission', 'publication', 'deletion')),
    committed_at TEXT NOT NULL,
    PRIMARY KEY (campaign_slug, object_kind, object_ref, revision),
    CHECK ((tombstone = 1 AND primary_bytes IS NULL AND secondary_bytes IS NULL
            AND primary_sha256 IS NULL AND secondary_sha256 IS NULL)
        OR (tombstone = 0 AND primary_bytes IS NOT NULL AND primary_sha256 IS NOT NULL
            AND ((object_kind = 'character' AND secondary_bytes IS NOT NULL AND secondary_sha256 IS NOT NULL)
              OR (object_kind <> 'character' AND secondary_bytes IS NULL AND secondary_sha256 IS NULL)))),
    FOREIGN KEY (actor_user_id) REFERENCES users(id)
);
CREATE TABLE IF NOT EXISTS committed_source_current (
    campaign_slug TEXT NOT NULL,
    object_kind TEXT NOT NULL CHECK (object_kind IN ('config', 'character', 'page')),
    object_ref TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK (revision > 0),
    PRIMARY KEY (campaign_slug, object_kind, object_ref),
    FOREIGN KEY (campaign_slug, object_kind, object_ref, revision)
      REFERENCES committed_source_generations(campaign_slug, object_kind, object_ref, revision)
);
CREATE TRIGGER IF NOT EXISTS committed_source_current_monotonic
BEFORE UPDATE ON committed_source_current
WHEN NEW.campaign_slug <> OLD.campaign_slug OR NEW.object_kind <> OLD.object_kind
  OR NEW.object_ref <> OLD.object_ref OR NEW.revision <= OLD.revision
BEGIN SELECT RAISE(ABORT, 'committed source pointer must advance'); END;
CREATE TRIGGER IF NOT EXISTS committed_source_current_no_delete
BEFORE DELETE ON committed_source_current
BEGIN SELECT RAISE(ABORT, 'committed source pointer cannot be removed'); END;
CREATE TRIGGER IF NOT EXISTS committed_source_generations_no_update
BEFORE UPDATE ON committed_source_generations
BEGIN SELECT RAISE(ABORT, 'committed source generations are immutable'); END;
CREATE TRIGGER IF NOT EXISTS committed_source_generations_no_delete
BEFORE DELETE ON committed_source_generations
BEGIN SELECT RAISE(ABORT, 'committed source generations are immutable'); END;
CREATE TABLE IF NOT EXISTS committed_source_admission (
    campaign_slug TEXT NOT NULL,
    object_kind TEXT NOT NULL CHECK (object_kind IN ('config', 'character', 'page')),
    object_ref TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('admitted', 'blocked')),
    reason_code TEXT NOT NULL,
    revision INTEGER,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (campaign_slug, object_kind, object_ref),
    CHECK ((status = 'admitted' AND revision IS NOT NULL) OR (status = 'blocked' AND revision IS NULL))
);
CREATE TABLE IF NOT EXISTS committed_source_admission_receipts (
    campaign_slug TEXT NOT NULL,
    object_kind TEXT NOT NULL CHECK (object_kind IN ('config', 'character', 'page')),
    object_ref TEXT NOT NULL,
    receipt_sha256 TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK (revision > 0),
    admitted_at TEXT NOT NULL,
    PRIMARY KEY (campaign_slug, object_kind, object_ref, receipt_sha256),
    FOREIGN KEY (campaign_slug, object_kind, object_ref, revision)
      REFERENCES committed_source_generations(campaign_slug, object_kind, object_ref, revision)
);
CREATE TABLE IF NOT EXISTS committed_source_publications (
    operation_id TEXT PRIMARY KEY,
    campaign_slug TEXT NOT NULL,
    object_kind TEXT NOT NULL CHECK (object_kind IN ('config', 'character', 'page')),
    object_ref TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('prepared', 'committed', 'conflict', 'abandoned')),
    expected_revision INTEGER,
    expected_primary_sha256 TEXT,
    expected_secondary_sha256 TEXT,
    desired_primary_bytes BLOB,
    desired_secondary_bytes BLOB,
    desired_primary_sha256 TEXT,
    desired_secondary_sha256 TEXT,
    committed_revision INTEGER,
    actor_user_id INTEGER,
    error_code TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (actor_user_id) REFERENCES users(id)
);
CREATE INDEX IF NOT EXISTS idx_committed_source_publications_object
ON committed_source_publications(campaign_slug, object_kind, object_ref, state);
CREATE TABLE IF NOT EXISTS committed_source_mirrors (
    campaign_slug TEXT NOT NULL,
    object_kind TEXT NOT NULL CHECK (object_kind IN ('config', 'character', 'page')),
    object_ref TEXT NOT NULL,
    expected_primary_sha256 TEXT,
    expected_secondary_sha256 TEXT,
    mirrored_revision INTEGER,
    state TEXT NOT NULL CHECK (state IN ('unknown', 'matching', 'pending', 'conflict', 'missing')),
    draft_primary_bytes BLOB,
    draft_secondary_bytes BLOB,
    observed_primary_sha256 TEXT,
    observed_secondary_sha256 TEXT,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (campaign_slug, object_kind, object_ref)
);
CREATE TABLE IF NOT EXISTS committed_source_outbox (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    campaign_slug TEXT NOT NULL,
    object_kind TEXT NOT NULL CHECK (object_kind IN ('config', 'character', 'page')),
    object_ref TEXT NOT NULL,
    revision INTEGER NOT NULL,
    expected_primary_sha256 TEXT,
    expected_secondary_sha256 TEXT,
    state TEXT NOT NULL CHECK (state IN ('pending', 'retry', 'conflict', 'complete')),
    attempt_count INTEGER NOT NULL DEFAULT 0 CHECK (attempt_count >= 0),
    error_code TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (campaign_slug, object_kind, object_ref, revision),
    FOREIGN KEY (campaign_slug, object_kind, object_ref, revision)
      REFERENCES committed_source_generations(campaign_slug, object_kind, object_ref, revision)
);
CREATE TABLE IF NOT EXISTS committed_source_activation (
    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
    activated INTEGER NOT NULL DEFAULT 0 CHECK (activated IN (0, 1)),
    activated_at TEXT,
    coverage_version INTEGER NOT NULL DEFAULT 0,
    schema_version INTEGER NOT NULL DEFAULT 15,
    CHECK ((activated = 0 AND activated_at IS NULL) OR (activated = 1 AND activated_at IS NOT NULL))
);
INSERT OR IGNORE INTO committed_source_activation(singleton, activated, coverage_version, schema_version)
VALUES (1, 0, 0, 15);
CREATE TRIGGER IF NOT EXISTS committed_source_activation_no_insert_active
BEFORE INSERT ON committed_source_activation WHEN NEW.activated <> 0
BEGIN SELECT RAISE(ABORT, 'committed source activation is not available'); END;
CREATE TRIGGER IF NOT EXISTS committed_source_activation_no_update_active
BEFORE UPDATE ON committed_source_activation WHEN NEW.activated <> 0
BEGIN SELECT RAISE(ABORT, 'committed source activation is not available'); END;
CREATE TRIGGER IF NOT EXISTS committed_source_activation_no_delete
BEFORE DELETE ON committed_source_activation
BEGIN SELECT RAISE(ABORT, 'committed source activation marker is permanent'); END;
"""
SCHEMA_V15_SQL = SCHEMA_V14_SQL + "\n" + _COMMITTED_SOURCE_SCHEMA_SQL
_COMMITTED_IMAGE_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS committed_page_images (
 campaign_slug TEXT NOT NULL,
 object_kind TEXT NOT NULL DEFAULT 'page' CHECK(object_kind = 'page'),
 page_ref TEXT NOT NULL,
 revision INTEGER NOT NULL CHECK(revision > 0),
 asset_ref TEXT NOT NULL,
 sha256 TEXT NOT NULL CHECK(length(sha256) = 64),
 image_bytes BLOB NOT NULL CHECK(length(image_bytes) > 0 AND length(image_bytes) <= 8388608),
 PRIMARY KEY(campaign_slug, page_ref, revision, asset_ref),
 FOREIGN KEY(campaign_slug, object_kind, page_ref, revision)
 REFERENCES committed_source_generations(campaign_slug, object_kind, object_ref, revision)
);
CREATE TRIGGER IF NOT EXISTS committed_page_images_no_update BEFORE UPDATE ON committed_page_images
BEGIN SELECT RAISE(ABORT, 'committed image bytes are immutable'); END;
CREATE TRIGGER IF NOT EXISTS committed_page_images_no_delete BEFORE DELETE ON committed_page_images
BEGIN SELECT RAISE(ABORT, 'committed image bytes are immutable'); END;
"""
SCHEMA_V16_SQL = SCHEMA_V15_SQL + "\n" + _COMMITTED_IMAGE_SCHEMA_SQL
_COMMITTED_CHARACTER_PORTRAIT_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS committed_character_portraits (
 campaign_slug TEXT NOT NULL,
 object_kind TEXT NOT NULL DEFAULT 'character' CHECK(object_kind = 'character'),
 character_slug TEXT NOT NULL,
 revision INTEGER NOT NULL CHECK(revision > 0),
 asset_ref TEXT NOT NULL,
 sha256 TEXT NOT NULL CHECK(length(sha256) = 64),
 image_bytes BLOB NOT NULL CHECK(length(image_bytes) > 0 AND length(image_bytes) <= 8388608),
 PRIMARY KEY(campaign_slug, character_slug, revision),
 FOREIGN KEY(campaign_slug, object_kind, character_slug, revision)
 REFERENCES committed_source_generations(campaign_slug, object_kind, object_ref, revision)
);
CREATE TRIGGER IF NOT EXISTS committed_character_portraits_no_update
BEFORE UPDATE ON committed_character_portraits
BEGIN SELECT RAISE(ABORT, 'committed portrait bytes are immutable'); END;
CREATE TRIGGER IF NOT EXISTS committed_character_portraits_no_delete
BEFORE DELETE ON committed_character_portraits
BEGIN SELECT RAISE(ABORT, 'committed portrait bytes are immutable'); END;
"""
SCHEMA_V17_SQL = SCHEMA_V16_SQL + "\n" + _COMMITTED_CHARACTER_PORTRAIT_SCHEMA_SQL
_COMMITTED_ACTIVATION_V18_SQL = """
DROP TRIGGER IF EXISTS committed_source_activation_no_update_active;
UPDATE committed_source_activation SET schema_version = 18
WHERE singleton = 1 AND activated = 0 AND schema_version = 15;
CREATE TRIGGER committed_source_activation_no_update_active
BEFORE UPDATE ON committed_source_activation
WHEN NOT (
    OLD.singleton = 1 AND NEW.singleton = 1
    AND OLD.activated = 0 AND NEW.activated = 1
    AND OLD.activated_at IS NULL AND NEW.activated_at IS NOT NULL
    AND OLD.coverage_version = 0 AND NEW.coverage_version = 1
    AND OLD.schema_version = 18 AND NEW.schema_version = 18
)
BEGIN SELECT RAISE(ABORT, 'committed source activation is one-way'); END;
"""
CURRENT_SCHEMA_SQL = SCHEMA_V17_SQL + "\n" + _COMMITTED_ACTIVATION_V18_SQL


class MigrationError(RuntimeError):
    """Raised when migration metadata or execution cannot be trusted."""


@dataclass(frozen=True, slots=True)
class MigrationHooks:
    """Fault-injection seams used by migration transaction tests."""

    before_migration: Callable[[int, str], None] | None = None
    before_statement: Callable[[int, str], None] | None = None
    after_statement: Callable[[int, str], None] | None = None
    before_ledger_insert: Callable[[int, str], None] | None = None
    after_ledger_insert: Callable[[int, str], None] | None = None


@dataclass(frozen=True, slots=True)
class Migration:
    version: int
    name: str
    checksum: str
    payload: "MigrationPayload"


@dataclass(frozen=True, slots=True)
class ColumnAddition:
    name: str
    sql: str
    after_add_statements: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class TransformSpec:
    table: str | None
    additions: tuple[ColumnAddition, ...] = ()
    statements: tuple[str, ...] = ()
    current_schema_tokens: tuple[str, ...] = ()
    skip_when_table_missing: bool = False


@dataclass(frozen=True, slots=True)
class MigrationPayload:
    schema_sql: str
    transforms: tuple[TransformSpec, ...]
    data_backfill: str | None = None


@dataclass(frozen=True, slots=True)
class MigrationResult:
    from_version: int
    to_version: int
    applied_versions: tuple[int, ...]
    applied_names: tuple[str, ...]
    backup_evidence: SQLiteSnapshotEvidence | None
    no_op: bool

    @property
    def backup_path(self) -> Path | None:
        if self.backup_evidence is None:
            return None
        return self.backup_evidence.final_path


class MigrationContext:
    def __init__(
        self,
        connection: sqlite3.Connection,
        *,
        hooks: MigrationHooks,
    ) -> None:
        self.connection = connection
        self.hooks = hooks
        self.statement_count = 0

    def execute(self, sql: str, parameters: tuple[object, ...] = ()) -> sqlite3.Cursor:
        self.statement_count += 1
        if self.hooks.before_statement is not None:
            self.hooks.before_statement(self.statement_count, sql)
        cursor = self.connection.execute(sql, parameters)
        if self.hooks.after_statement is not None:
            self.hooks.after_statement(self.statement_count, sql)
        return cursor


_BASELINE_NAME = "0001_legacy_current_baseline"
_BASELINE_PAYLOAD = MigrationPayload(
    schema_sql=BASELINE_SCHEMA_SQL,
    transforms=(
        TransformSpec(
            table="user_preferences",
            additions=(
                ColumnAddition(
                    "session_chat_order",
                    "ALTER TABLE user_preferences ADD COLUMN session_chat_order TEXT NOT NULL DEFAULT 'newest_first'",
                ),
                ColumnAddition(
                    "frontend_mode",
                    "ALTER TABLE user_preferences ADD COLUMN frontend_mode TEXT NOT NULL DEFAULT 'flask'",
                ),
            ),
        ),
        TransformSpec(
            table="campaign_system_policies",
            additions=(
                ColumnAddition(
                    "allow_dm_shared_core_entry_edits",
                    """ALTER TABLE campaign_system_policies
                    ADD COLUMN allow_dm_shared_core_entry_edits INTEGER NOT NULL DEFAULT 0""",
                ),
            ),
        ),
        TransformSpec(
            table="campaign_visibility_settings",
            current_schema_tokens=("'systems'", "'combat'", "'dm_content'"),
            statements=(
                "ALTER TABLE campaign_visibility_settings RENAME TO campaign_visibility_settings_legacy",
                """CREATE TABLE campaign_visibility_settings (
                    campaign_slug TEXT NOT NULL,
                    scope TEXT NOT NULL CHECK (scope IN (
                        'campaign', 'wiki', 'systems', 'session', 'combat', 'characters', 'dm_content'
                    )),
                    visibility TEXT NOT NULL CHECK (visibility IN ('public', 'players', 'dm', 'private')),
                    updated_at TEXT NOT NULL,
                    updated_by_user_id INTEGER,
                    PRIMARY KEY (campaign_slug, scope),
                    FOREIGN KEY (updated_by_user_id) REFERENCES users(id)
                )""",
                """INSERT INTO campaign_visibility_settings
                (campaign_slug, scope, visibility, updated_at, updated_by_user_id)
                SELECT campaign_slug, scope, visibility, updated_at, updated_by_user_id
                FROM campaign_visibility_settings_legacy""",
                "DROP TABLE campaign_visibility_settings_legacy",
            ),
        ),
        TransformSpec(
            table="campaign_session_messages",
            additions=(
                ColumnAddition(
                    "recipient_scope",
                    """ALTER TABLE campaign_session_messages
                    ADD COLUMN recipient_scope TEXT NOT NULL DEFAULT 'global'""",
                ),
                ColumnAddition(
                    "recipient_user_id",
                    "ALTER TABLE campaign_session_messages ADD COLUMN recipient_user_id INTEGER",
                ),
            ),
            statements=(
                """CREATE INDEX IF NOT EXISTS idx_campaign_session_messages_session_recipient
                ON campaign_session_messages(
                    session_id, recipient_scope, recipient_user_id, created_at, id
                )""",
            ),
        ),
        TransformSpec(
            table="campaign_session_articles",
            additions=(
                ColumnAddition(
                    "source_page_ref",
                    """ALTER TABLE campaign_session_articles
                    ADD COLUMN source_page_ref TEXT NOT NULL DEFAULT ''""",
                ),
            ),
        ),
        TransformSpec(
            table=None,
            statements=(
                """CREATE TABLE IF NOT EXISTS campaign_session_states (
                    campaign_slug TEXT PRIMARY KEY,
                    revision INTEGER NOT NULL DEFAULT 1,
                    updated_at TEXT NOT NULL,
                    updated_by_user_id INTEGER,
                    FOREIGN KEY (updated_by_user_id) REFERENCES users(id)
                )""",
            ),
        ),
        TransformSpec(
            table="campaign_combat_trackers",
            skip_when_table_missing=True,
            additions=(
                ColumnAddition(
                    "revision",
                    """ALTER TABLE campaign_combat_trackers
                    ADD COLUMN revision INTEGER NOT NULL DEFAULT 1""",
                ),
            ),
            statements=(
                """UPDATE campaign_combat_trackers SET revision = CASE
                WHEN revision IS NULL OR revision < 1 THEN 1 ELSE revision END""",
            ),
        ),
        TransformSpec(
            table="campaign_combatants",
            skip_when_table_missing=True,
            additions=(
                ColumnAddition(
                    "revision",
                    "ALTER TABLE campaign_combatants ADD COLUMN revision INTEGER NOT NULL DEFAULT 1",
                ),
            ),
            statements=(
                """UPDATE campaign_combatants SET revision = CASE
                WHEN revision IS NULL OR revision < 1 THEN 1 ELSE revision END""",
            ),
        ),
        TransformSpec(
            table="campaign_combatants",
            skip_when_table_missing=True,
            additions=(
                ColumnAddition(
                    "source_kind",
                    """ALTER TABLE campaign_combatants
                    ADD COLUMN source_kind TEXT NOT NULL DEFAULT 'manual_npc'""",
                ),
                ColumnAddition(
                    "source_ref",
                    "ALTER TABLE campaign_combatants ADD COLUMN source_ref TEXT NOT NULL DEFAULT ''",
                ),
                ColumnAddition(
                    "player_detail_visible",
                    """ALTER TABLE campaign_combatants
                    ADD COLUMN player_detail_visible INTEGER NOT NULL DEFAULT 0""",
                ),
            ),
            statements=(
                """UPDATE campaign_combatants SET source_kind = CASE
                WHEN character_slug IS NOT NULL
                    AND TRIM(COALESCE(source_kind, '')) IN ('', 'manual_npc') THEN 'character'
                WHEN TRIM(COALESCE(source_kind, '')) = '' THEN 'manual_npc'
                ELSE source_kind END""",
                """UPDATE campaign_combatants SET source_ref = CASE
                WHEN source_kind = 'character' THEN COALESCE(character_slug, '')
                WHEN source_ref IS NULL THEN '' ELSE source_ref END""",
                """UPDATE campaign_combatants SET player_detail_visible = CASE
                WHEN combatant_type = 'player_character' THEN 1
                WHEN COALESCE(player_detail_visible, 0) NOT IN (0, 1) THEN 0
                ELSE COALESCE(player_detail_visible, 0) END""",
            ),
        ),
        TransformSpec(
            table="campaign_combatants",
            skip_when_table_missing=True,
            additions=(
                ColumnAddition(
                    "dexterity_modifier",
                    """ALTER TABLE campaign_combatants
                    ADD COLUMN dexterity_modifier INTEGER NOT NULL DEFAULT 0""",
                    (
                        """UPDATE campaign_combatants
                        SET dexterity_modifier = COALESCE(initiative_bonus, 0)""",
                    ),
                ),
                ColumnAddition(
                    "initiative_priority",
                    """ALTER TABLE campaign_combatants
                    ADD COLUMN initiative_priority INTEGER NOT NULL DEFAULT 1""",
                ),
            ),
            statements=(
                """UPDATE campaign_combatants SET initiative_priority = CASE
                WHEN initiative_priority IS NULL OR initiative_priority < 1
                THEN 1 ELSE initiative_priority END""",
                """CREATE INDEX IF NOT EXISTS idx_campaign_combatants_campaign_order_v2
                ON campaign_combatants(
                    campaign_slug, turn_value DESC, dexterity_modifier DESC,
                    initiative_priority, display_name, id
                )""",
            ),
        ),
        TransformSpec(
            table=None,
            statements=(
                """CREATE TABLE IF NOT EXISTS campaign_combatant_resource_counters (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    combatant_id INTEGER NOT NULL,
                    resource_key TEXT NOT NULL,
                    label TEXT NOT NULL,
                    current_value INTEGER NOT NULL DEFAULT 0,
                    max_value INTEGER NOT NULL DEFAULT 0,
                    reset_label TEXT NOT NULL DEFAULT '',
                    source_label TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    created_by_user_id INTEGER,
                    updated_by_user_id INTEGER,
                    UNIQUE (combatant_id, resource_key),
                    CHECK (current_value >= 0),
                    CHECK (max_value >= 0),
                    CHECK (current_value <= max_value),
                    FOREIGN KEY (combatant_id) REFERENCES campaign_combatants(id) ON DELETE CASCADE,
                    FOREIGN KEY (created_by_user_id) REFERENCES users(id),
                    FOREIGN KEY (updated_by_user_id) REFERENCES users(id)
                )""",
                """CREATE TABLE IF NOT EXISTS campaign_combatant_resource_notes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    combatant_id INTEGER NOT NULL,
                    label TEXT NOT NULL,
                    note TEXT NOT NULL,
                    source_label TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    created_by_user_id INTEGER,
                    FOREIGN KEY (combatant_id) REFERENCES campaign_combatants(id) ON DELETE CASCADE,
                    FOREIGN KEY (created_by_user_id) REFERENCES users(id)
                )""",
                """CREATE INDEX IF NOT EXISTS idx_campaign_combatant_resource_counters_combatant
                ON campaign_combatant_resource_counters(combatant_id, resource_key, id)""",
                """CREATE INDEX IF NOT EXISTS idx_campaign_combatant_resource_notes_combatant
                ON campaign_combatant_resource_notes(combatant_id, id)""",
            ),
        ),
        TransformSpec(
            table="campaign_dm_statblocks",
            skip_when_table_missing=True,
            additions=(
                ColumnAddition(
                    "subsection",
                    """ALTER TABLE campaign_dm_statblocks
                    ADD COLUMN subsection TEXT NOT NULL DEFAULT ''""",
                ),
            ),
            statements=(
                """UPDATE campaign_dm_statblocks SET subsection = 'Malverine Minions'
                WHERE campaign_slug = 'linden-pass'
                AND TRIM(COALESCE(subsection, '')) = ''
                AND LOWER(TRIM(COALESCE(title, ''))) IN
                ('eyestitched watcher', 'earless listener', 'mute scribe')""",
            ),
        ),
    )
)
_BASELINE_CHECKSUM = "bf860bf11bb6c9bc8410c57cba91951825248d69a4bd52bd545bff1b2f717a16"
_CHECKSUM_PATTERN = re.compile(r"[0-9a-f]{64}\Z")

_PLAYER_WIKI_RECONCILIATION_NAME = "0002_player_wiki_reconciliation_operations"
_PLAYER_WIKI_RECONCILIATION_PAYLOAD = MigrationPayload(
    schema_sql=SCHEMA_V2_SQL,
    transforms=(),
)
_PLAYER_WIKI_RECONCILIATION_CHECKSUM = "30f45aa2aad64bd50e19760051b6d634b51a1c8f947614b82873d9e96d081d9c"

_PLAYER_WIKI_DELETION_RECONCILIATION_NAME = "0003_player_wiki_deletion_reconciliation_operations"
_PLAYER_WIKI_DELETION_RECONCILIATION_PAYLOAD = MigrationPayload(
    schema_sql=SCHEMA_V3_SQL,
    transforms=(),
)
_PLAYER_WIKI_DELETION_RECONCILIATION_CHECKSUM = "78c9613b4b69c713c30f36809b1538092cdc32da88df67a8c69704489efb50d0"

_CHARACTER_RECONCILIATION_NAME = "0004_character_reconciliation_operations"
_CHARACTER_RECONCILIATION_PAYLOAD = MigrationPayload(
    schema_sql=SCHEMA_V4_SQL,
    transforms=(),
)
_CHARACTER_RECONCILIATION_CHECKSUM = "7555546c534606e8bb43f745df99d870bcab6ceb6029eaddd7716a8f1aa447e4"

_CHARACTER_RECONCILIATION_UPDATES_NAME = "0005_character_reconciliation_updates"
_CHARACTER_RECONCILIATION_UPDATES_PAYLOAD = MigrationPayload(
    schema_sql=SCHEMA_V5_SQL,
    transforms=(
        TransformSpec(
            table="character_reconciliation_operations",
            statements=(
                "ALTER TABLE character_reconciliation_operations RENAME TO character_reconciliation_operations_v4",
                _CHARACTER_RECONCILIATION_UPDATE_TABLE_SQL,
                """INSERT INTO character_reconciliation_operations (
                    operation_id, campaign_slug, character_slug, operation_kind,
                    previous_definition_digest, desired_definition_digest,
                    previous_import_digest, desired_import_digest,
                    previous_state_digest, desired_state_digest,
                    previous_state_revision, desired_state_revision,
                    desired_definition_yaml, desired_import_yaml,
                    state, error_code, created_at, updated_at
                )
                SELECT
                    operation_id, campaign_slug, character_slug, operation_kind,
                    previous_definition_digest, desired_definition_digest,
                    previous_import_digest, desired_import_digest,
                    previous_state_digest, desired_state_digest,
                    0, 1,
                    desired_definition_yaml, desired_import_yaml,
                    state, error_code, created_at, updated_at
                FROM character_reconciliation_operations_v4""",
                "DROP TABLE character_reconciliation_operations_v4",
                """CREATE UNIQUE INDEX IF NOT EXISTS idx_character_reconciliation_active_character
                ON character_reconciliation_operations(campaign_slug, character_slug)
                WHERE state IN ('prepared', 'repository_pending', 'conflict')""",
                """CREATE INDEX IF NOT EXISTS idx_character_reconciliation_recovery
                ON character_reconciliation_operations(state, updated_at, operation_id)""",
            ),
        ),
    ),
)
_CHARACTER_RECONCILIATION_UPDATES_CHECKSUM = "c2175e95c1c02aab259e4d5d4fbff4e7c5bb9ddc991a510f837c08752162b8ee"

_CHARACTER_REIMPORT_RECONCILIATION_NAME = "0006_character_reimport_reconciliation"
_CHARACTER_REIMPORT_RECONCILIATION_PAYLOAD = MigrationPayload(
    schema_sql=SCHEMA_V6_SQL,
    transforms=(
        TransformSpec(
            table="character_reconciliation_operations",
            statements=(
                "ALTER TABLE character_reconciliation_operations RENAME TO character_reconciliation_operations_v5",
                _CHARACTER_RECONCILIATION_REIMPORT_TABLE_SQL,
                """INSERT INTO character_reconciliation_operations (
                    operation_id, campaign_slug, character_slug, operation_kind,
                    previous_definition_digest, desired_definition_digest,
                    previous_import_digest, desired_import_digest,
                    previous_state_digest, desired_state_digest,
                    previous_state_revision, desired_state_revision,
                    desired_definition_yaml, desired_import_yaml,
                    state, error_code, created_at, updated_at
                )
                SELECT
                    operation_id, campaign_slug, character_slug, operation_kind,
                    previous_definition_digest, desired_definition_digest,
                    previous_import_digest, desired_import_digest,
                    previous_state_digest, desired_state_digest,
                    previous_state_revision, desired_state_revision,
                    desired_definition_yaml, desired_import_yaml,
                    state, error_code, created_at, updated_at
                FROM character_reconciliation_operations_v5""",
                "DROP TABLE character_reconciliation_operations_v5",
                """CREATE UNIQUE INDEX IF NOT EXISTS idx_character_reconciliation_active_character
                ON character_reconciliation_operations(campaign_slug, character_slug)
                WHERE state IN ('prepared', 'repository_pending', 'conflict')""",
                """CREATE INDEX IF NOT EXISTS idx_character_reconciliation_recovery
                ON character_reconciliation_operations(state, updated_at, operation_id)""",
            ),
        ),
    ),
)
_CHARACTER_REIMPORT_RECONCILIATION_CHECKSUM = "7391aad507569340900014e6f682846c0aa900bc78adcf93a55056a4b27921b9"

_CHARACTER_CONTENT_API_UPDATE_RECONCILIATION_NAME = (
    "0007_character_content_api_update_reconciliation"
)
_CHARACTER_CONTENT_API_UPDATE_RECONCILIATION_PAYLOAD = MigrationPayload(
    schema_sql=SCHEMA_V7_SQL,
    transforms=(
        TransformSpec(
            table="character_reconciliation_operations",
            statements=(
                "ALTER TABLE character_reconciliation_operations RENAME TO character_reconciliation_operations_v6",
                _CHARACTER_RECONCILIATION_CONTENT_API_UPDATE_TABLE_SQL,
                """INSERT INTO character_reconciliation_operations (
                    operation_id, campaign_slug, character_slug, operation_kind,
                    previous_definition_digest, desired_definition_digest,
                    previous_import_digest, desired_import_digest,
                    previous_state_digest, desired_state_digest,
                    previous_state_revision, desired_state_revision,
                    desired_definition_yaml, desired_import_yaml,
                    state, error_code, created_at, updated_at
                )
                SELECT
                    operation_id, campaign_slug, character_slug, operation_kind,
                    previous_definition_digest, desired_definition_digest,
                    previous_import_digest, desired_import_digest,
                    previous_state_digest, desired_state_digest,
                    previous_state_revision, desired_state_revision,
                    desired_definition_yaml, desired_import_yaml,
                    state, error_code, created_at, updated_at
                FROM character_reconciliation_operations_v6""",
                "DROP TABLE character_reconciliation_operations_v6",
                """CREATE UNIQUE INDEX IF NOT EXISTS idx_character_reconciliation_active_character
                ON character_reconciliation_operations(campaign_slug, character_slug)
                WHERE state IN ('prepared', 'repository_pending', 'conflict')""",
                """CREATE INDEX IF NOT EXISTS idx_character_reconciliation_recovery
                ON character_reconciliation_operations(state, updated_at, operation_id)""",
            ),
        ),
    ),
)
_CHARACTER_CONTENT_API_UPDATE_RECONCILIATION_CHECKSUM = (
    "195f243934c7aa7feb9c7ca23f0c63f2768fb3236d537bf973ef7e3d58ecd123"
)

_CHARACTER_PORTRAIT_RECONCILIATION_NAME = "0008_character_portrait_reconciliation"
_CHARACTER_PORTRAIT_RECONCILIATION_PAYLOAD = MigrationPayload(
    schema_sql=SCHEMA_V8_SQL,
    transforms=(
        TransformSpec(
            table="character_reconciliation_operations",
            statements=(
                "ALTER TABLE character_reconciliation_operations RENAME TO character_reconciliation_operations_v7",
                _CHARACTER_RECONCILIATION_PORTRAIT_TABLE_SQL,
                """INSERT INTO character_reconciliation_operations (
                    operation_id, campaign_slug, character_slug, operation_kind,
                    previous_definition_digest, desired_definition_digest,
                    previous_import_digest, desired_import_digest,
                    previous_state_digest, desired_state_digest,
                    previous_state_revision, desired_state_revision,
                    desired_definition_yaml, desired_import_yaml,
                    state, error_code, created_at, updated_at
                )
                SELECT
                    operation_id, campaign_slug, character_slug, operation_kind,
                    previous_definition_digest, desired_definition_digest,
                    previous_import_digest, desired_import_digest,
                    previous_state_digest, desired_state_digest,
                    previous_state_revision, desired_state_revision,
                    desired_definition_yaml, desired_import_yaml,
                    state, error_code, created_at, updated_at
                FROM character_reconciliation_operations_v7""",
                "DROP TABLE character_reconciliation_operations_v7",
                """CREATE UNIQUE INDEX IF NOT EXISTS idx_character_reconciliation_active_character
                ON character_reconciliation_operations(campaign_slug, character_slug)
                WHERE state IN ('prepared', 'repository_pending', 'conflict')""",
                """CREATE INDEX IF NOT EXISTS idx_character_reconciliation_recovery
                ON character_reconciliation_operations(state, updated_at, operation_id)""",
            ),
        ),
    ),
)
_CHARACTER_PORTRAIT_RECONCILIATION_CHECKSUM = (
    "27dc0edeae3176be3d3948e9e7ac0c3256b765d9bdb591167385c5127443e273"
)

_CHARACTER_DELETION_RECONCILIATION_NAME = "0009_character_deletion_reconciliation"
_CHARACTER_DELETION_RECONCILIATION_PAYLOAD = MigrationPayload(
    schema_sql=SCHEMA_V9_SQL,
    transforms=(
        TransformSpec(
            table=None,
            statements=(
                _CHARACTER_DELETION_RECONCILIATION_SCHEMA_SQL,
                _CHARACTER_DELETION_ACTIVE_INDEX_SQL,
                _CHARACTER_DELETION_RECOVERY_INDEX_SQL,
            ),
        ),
    ),
)
_CHARACTER_DELETION_RECONCILIATION_CHECKSUM = (
    "16c02b801a5a85699eb471496f5e771c3e9c356722e9033a6b9e7158ca3ef14b"
)

_CAMPAIGN_ENCOUNTER_PRESETS_NAME = "0010_campaign_encounter_presets"
_CAMPAIGN_ENCOUNTER_PRESETS_PAYLOAD = MigrationPayload(
    schema_sql=SCHEMA_V10_SQL,
    transforms=(),
)
_CAMPAIGN_ENCOUNTER_PRESETS_CHECKSUM = (
    "d2b357423833f17c401f28b8105e6bbd9d01ca63cc14d669d89ab0a5c1edfba9"
)

_CHARACTER_UPDATE_APPLY_NAME = "0011_character_update_apply"
_CHARACTER_UPDATE_APPLY_PAYLOAD = MigrationPayload(
    schema_sql=SCHEMA_V11_SQL,
    transforms=(
        TransformSpec(
            table="character_reconciliation_operations",
            statements=(
                "ALTER TABLE character_reconciliation_operations RENAME TO character_reconciliation_operations_v10",
                _CHARACTER_RECONCILIATION_UPDATE_APPLY_TABLE_SQL,
                """INSERT INTO character_reconciliation_operations (
                    operation_id, campaign_slug, character_slug, operation_kind,
                    previous_definition_digest, desired_definition_digest,
                    previous_import_digest, desired_import_digest,
                    previous_state_digest, desired_state_digest,
                    previous_state_revision, desired_state_revision,
                    desired_definition_yaml, desired_import_yaml,
                    previous_asset_ref, desired_asset_ref,
                    previous_asset_digest, desired_asset_digest,
                    desired_asset_bytes,
                    audit_event_type, audit_actor_user_id,
                    audit_target_user_id, audit_metadata_json,
                    state, error_code, created_at, updated_at
                )
                SELECT
                    operation_id, campaign_slug, character_slug, operation_kind,
                    previous_definition_digest, desired_definition_digest,
                    previous_import_digest, desired_import_digest,
                    previous_state_digest, desired_state_digest,
                    previous_state_revision, desired_state_revision,
                    desired_definition_yaml, desired_import_yaml,
                    previous_asset_ref, desired_asset_ref,
                    previous_asset_digest, desired_asset_digest,
                    desired_asset_bytes,
                    NULL, NULL, NULL, NULL,
                    state, error_code, created_at, updated_at
                FROM character_reconciliation_operations_v10""",
                "DROP TABLE character_reconciliation_operations_v10",
                """CREATE UNIQUE INDEX IF NOT EXISTS idx_character_reconciliation_active_character
                ON character_reconciliation_operations(campaign_slug, character_slug)
                WHERE state IN ('prepared', 'repository_pending', 'conflict')""",
                """CREATE INDEX IF NOT EXISTS idx_character_reconciliation_recovery
                ON character_reconciliation_operations(state, updated_at, operation_id)""",
            ),
        ),
    ),
)
_CHARACTER_UPDATE_APPLY_CHECKSUM = (
    "5fc2487223503f4a5a26f1b243355069c6228d40a81e9e68604ddcfd68bb9195"
)

_NPC_RECHARGE_METADATA_NAME = "0012_npc_recharge_metadata"
_NPC_RECHARGE_METADATA_PAYLOAD = MigrationPayload(
    schema_sql=SCHEMA_V12_SQL,
    transforms=(
        TransformSpec(
            table="campaign_combatant_resource_counters",
            statements=(
                "ALTER TABLE campaign_combatant_resource_counters RENAME TO campaign_combatant_resource_counters_v11",
                _NPC_RESOURCE_COUNTER_V12_TABLE_SQL,
                """INSERT INTO campaign_combatant_resource_counters (
                    id, combatant_id, resource_key, label, current_value, max_value,
                    reset_label, source_label, reset_kind, recharge_threshold,
                    created_at, updated_at, created_by_user_id, updated_by_user_id
                )
                SELECT
                    id, combatant_id, resource_key, label, current_value, max_value,
                    reset_label, source_label,
                    CASE WHEN lower(reset_label) = lower('Per day')
                        THEN 'daily' ELSE 'source' END,
                    NULL,
                    created_at, updated_at, created_by_user_id, updated_by_user_id
                FROM campaign_combatant_resource_counters_v11""",
                "DROP TABLE campaign_combatant_resource_counters_v11",
                """CREATE INDEX IF NOT EXISTS idx_campaign_combatant_resource_counters_combatant
                ON campaign_combatant_resource_counters(combatant_id, resource_key, id)""",
            ),
        ),
    ),
)
_NPC_RECHARGE_METADATA_CHECKSUM = (
    "bc9bf27297d3065424b398504a40074355c6a4579c859491b7d2c59ea60a21df"
)

_CAMPAIGN_SESSION_CLOSEOUTS_NAME = "0013_campaign_session_closeouts"
_CAMPAIGN_SESSION_CLOSEOUTS_PAYLOAD = MigrationPayload(
    schema_sql=SCHEMA_V13_SQL,
    transforms=(),
)
_CAMPAIGN_SESSION_CLOSEOUTS_CHECKSUM = (
    "5b22a2400de5360db911e6de51e5bbb7ceed70db7e27b6f035b5b7b2a774bfc1"
)

_SYSTEMS_REVISION_PAYLOAD = MigrationPayload(schema_sql=SCHEMA_V14_SQL, transforms=())
_SYSTEMS_REVISION_CHECKSUM = "69f3745d9d171e97e174887032f502b29fe14077d4c7b4ef2e4717daf341fa51"
_COMMITTED_SOURCE_PAYLOAD = MigrationPayload(schema_sql=SCHEMA_V15_SQL, transforms=())
_COMMITTED_SOURCE_CHECKSUM = "20a56573f27b5256121dbd11cc343fc496502cfdc218cfea606eadf80a466e45"

_COMMITTED_IMAGE_PAYLOAD = MigrationPayload(schema_sql=SCHEMA_V16_SQL, transforms=())
_COMMITTED_IMAGE_CHECKSUM = "f99b3e993e8fc2193dee4a1d1625a197db3a36d945eeff26a26ff19a74cc7b3d"
_COMMITTED_CHARACTER_PORTRAIT_PAYLOAD = MigrationPayload(schema_sql=SCHEMA_V17_SQL, transforms=())
_COMMITTED_CHARACTER_PORTRAIT_CHECKSUM = "4dd3eb97b6a7ad6b1d3d63519f9d81271c1714f534cf8e7343ddf31c042278d1"
_COMMITTED_ACTIVATION_V18_PAYLOAD = MigrationPayload(schema_sql=CURRENT_SCHEMA_SQL, transforms=())
_COMMITTED_ACTIVATION_V18_CHECKSUM = "65136e8ea080a3e9a12604fc9e6b7d43457f1cc54afa3b0550e3ca18fb423a35"

# Preserve the historical v18 payload above; this additive derived-data schema
# is installed only through the existing guarded migration/backup owner.
from .prepared_character_schema import PREPARED_CHARACTER_SCHEMA_SQL
from .prepared_campaign_availability import PREPARED_CAMPAIGN_SCHEMA_SQL
_PREPARED_READS_PAYLOAD = MigrationPayload(
    schema_sql=CURRENT_SCHEMA_SQL + "\n" + PREPARED_CHARACTER_SCHEMA_SQL
        + "\n" + PREPARED_CAMPAIGN_SCHEMA_SQL,
    transforms=(),
)
_PREPARED_READS_CHECKSUM = "d0edc376c3c16fa6f5a8037cb4f8fcb3af2e8fbd6e147f701fbdfeb3d001018a"
CURRENT_SCHEMA_SQL = _PREPARED_READS_PAYLOAD.schema_sql

from .prepared_character_live_schema import PREPARED_CHARACTER_LIVE_SCHEMA_SQL
_PREPARED_LIVE_PAYLOAD = MigrationPayload(
    schema_sql=CURRENT_SCHEMA_SQL + "\n" + PREPARED_CHARACTER_LIVE_SCHEMA_SQL,
    transforms=(),
)
_PREPARED_LIVE_CHECKSUM = "d4e2cc9ff619cf3c435c3dfa9bd21e330e86031cb491d369723e984bc8b79ee8"
CURRENT_SCHEMA_SQL = _PREPARED_LIVE_PAYLOAD.schema_sql

from .prepared_character_avatar_schema import PREPARED_CHARACTER_AVATAR_SCHEMA_SQL
_PREPARED_AVATAR_PAYLOAD = MigrationPayload(
    schema_sql=CURRENT_SCHEMA_SQL + "\n" + PREPARED_CHARACTER_AVATAR_SCHEMA_SQL,
    transforms=(),
)
_PREPARED_AVATAR_CHECKSUM = "c6915705612906470628756bad820500e35f98b18dd56dd11d17f68eda624d81"
CURRENT_SCHEMA_SQL = _PREPARED_AVATAR_PAYLOAD.schema_sql

from .prepared_character_resource_schema import PREPARED_CHARACTER_RESOURCE_SCHEMA_SQL
_PREPARED_RESOURCE_PAYLOAD = MigrationPayload(
    schema_sql=CURRENT_SCHEMA_SQL + "\n" + PREPARED_CHARACTER_RESOURCE_SCHEMA_SQL,
    transforms=(),
)
_PREPARED_RESOURCE_CHECKSUM = "4f87ab61401f74778c452ef946fdb9d1f01d4e2697075b38779d29dce8de783d"
CURRENT_SCHEMA_SQL = _PREPARED_RESOURCE_PAYLOAD.schema_sql

from .prepared_character_resource_schema_v2 import PREPARED_CHARACTER_RESOURCE_V2_SCHEMA_SQL
_PREPARED_RESOURCE_V2_PAYLOAD = MigrationPayload(
    schema_sql=CURRENT_SCHEMA_SQL + "\n" + PREPARED_CHARACTER_RESOURCE_V2_SCHEMA_SQL,
    transforms=(),
)
_PREPARED_RESOURCE_V2_CHECKSUM = "b14e683fcd60cfb0d2cdfe10c38ad4f57290c4d8be3ae101d1accb51e3bfa32d"
CURRENT_SCHEMA_SQL = _PREPARED_RESOURCE_V2_PAYLOAD.schema_sql

from .prepared_character_notes_schema import PREPARED_CHARACTER_NOTES_SCHEMA_SQL
_PREPARED_NOTES_PAYLOAD = MigrationPayload(
    schema_sql=CURRENT_SCHEMA_SQL + "\n" + PREPARED_CHARACTER_NOTES_SCHEMA_SQL,
    transforms=(),
)
_PREPARED_NOTES_CHECKSUM = "81358e3f98e9d3e544c6732fbe2de0c29d53c43817ebc8959b2fd0373c4e90d8"
CURRENT_SCHEMA_SQL = _PREPARED_NOTES_PAYLOAD.schema_sql

from .prepared_character_trigger_repair_schema import PREPARED_CHARACTER_TRIGGER_REPAIR_SCHEMA_SQL
_PREPARED_TRIGGER_REPAIR_PAYLOAD = MigrationPayload(
    schema_sql=CURRENT_SCHEMA_SQL + "\n" + PREPARED_CHARACTER_TRIGGER_REPAIR_SCHEMA_SQL,
    transforms=(),
)
_PREPARED_TRIGGER_REPAIR_CHECKSUM = "87848a25647fc7fb6cf524c03645332d153527e42e7249fa761f7e2dbb22fbef"
CURRENT_SCHEMA_SQL = _PREPARED_TRIGGER_REPAIR_PAYLOAD.schema_sql

from .prepared_character_duplicate_key_schema import PREPARED_CHARACTER_DUPLICATE_KEY_SCHEMA_SQL
_PREPARED_DUPLICATE_KEY_PAYLOAD = MigrationPayload(
    schema_sql=CURRENT_SCHEMA_SQL + "\n" + PREPARED_CHARACTER_DUPLICATE_KEY_SCHEMA_SQL,
    transforms=(),
)
_PREPARED_DUPLICATE_KEY_CHECKSUM = "909837d580d8a3799c76abd5092befa31d7067d5ecf9c1a4c8f0f5435a9bf9fb"
CURRENT_SCHEMA_SQL = _PREPARED_DUPLICATE_KEY_PAYLOAD.schema_sql

from .campaign_rules_settings import SCHEMA_SQL as CAMPAIGN_RULES_SETTINGS_SCHEMA_SQL
_CAMPAIGN_RULES_SETTINGS_PAYLOAD = MigrationPayload(
    schema_sql=CURRENT_SCHEMA_SQL + "\n" + CAMPAIGN_RULES_SETTINGS_SCHEMA_SQL,
    transforms=(),
)
CURRENT_SCHEMA_SQL = _CAMPAIGN_RULES_SETTINGS_PAYLOAD.schema_sql

_NATIVE_EDIT_AUDIT_JOURNAL_TABLE_SQL = _CHARACTER_RECONCILIATION_UPDATE_APPLY_TABLE_SQL.replace(
    "    ),\n    FOREIGN KEY (audit_actor_user_id)",
    """        OR (
            operation_kind = 'interactive_update'
            AND audit_event_type IS 'character_native_edited'
            AND (audit_actor_user_id IS NULL OR audit_actor_user_id > 0)
            AND audit_target_user_id IS NULL
            AND audit_metadata_json IS '{"source": "native_edit_confirmed"}'
        )
    ),
    FOREIGN KEY (audit_actor_user_id)""",
)
_NATIVE_EDIT_AUDIT_JOURNAL_COLUMNS = """
    operation_id, campaign_slug, character_slug, operation_kind,
    previous_definition_digest, desired_definition_digest,
    previous_import_digest, desired_import_digest,
    previous_state_digest, desired_state_digest,
    previous_state_revision, desired_state_revision,
    desired_definition_yaml, desired_import_yaml,
    previous_asset_ref, desired_asset_ref, previous_asset_digest, desired_asset_digest,
    desired_asset_bytes, audit_event_type, audit_actor_user_id,
    audit_target_user_id, audit_metadata_json, state, error_code, created_at, updated_at
"""
_NATIVE_EDIT_AUDIT_JOURNAL_PAYLOAD = MigrationPayload(
    schema_sql=(
        CURRENT_SCHEMA_SQL.replace(
            _CHARACTER_RECONCILIATION_UPDATE_APPLY_TABLE_SQL, _NATIVE_EDIT_AUDIT_JOURNAL_TABLE_SQL,
        )
        # Version 27 already installed these objects. Keep its frozen payload
        # intact and make their declarations idempotent for version 28 replay.
        .replace(
            CAMPAIGN_RULES_SETTINGS_SCHEMA_SQL,
            CAMPAIGN_RULES_SETTINGS_SCHEMA_SQL
            .replace("CREATE TABLE ", "CREATE TABLE IF NOT EXISTS ")
            .replace("CREATE TRIGGER ", "CREATE TRIGGER IF NOT EXISTS "),
        )
    ),
    transforms=(
        TransformSpec(
            table="character_reconciliation_operations",
            statements=(
                "ALTER TABLE character_reconciliation_operations RENAME TO character_reconciliation_operations_v27",
                _NATIVE_EDIT_AUDIT_JOURNAL_TABLE_SQL,
                f"""INSERT INTO character_reconciliation_operations ({_NATIVE_EDIT_AUDIT_JOURNAL_COLUMNS})
                SELECT {_NATIVE_EDIT_AUDIT_JOURNAL_COLUMNS}
                FROM character_reconciliation_operations_v27""",
                "DROP TABLE character_reconciliation_operations_v27",
                *_CHARACTER_RECONCILIATION_UPDATE_INDEX_SQL.strip().rstrip(";").split(";"),
            ),
        ),
    ),
)
CURRENT_SCHEMA_SQL = _NATIVE_EDIT_AUDIT_JOURNAL_PAYLOAD.schema_sql

# Migration 28 rebuilds the journal after creating its prepared invalidation
# triggers. Replaying the current declarations on the rebuilt table restores
# them with the same definitions used by the prepared compiler's schema proof.
_PREPARED_CHARACTER_JOURNAL_TRIGGERS_PAYLOAD = MigrationPayload(
    schema_sql=CURRENT_SCHEMA_SQL,
    transforms=(),
)

from .character_operation_holds import CHARACTER_OPERATION_HOLDS_SCHEMA_SQL
_CHARACTER_OPERATION_HOLDS_PAYLOAD = MigrationPayload(
    schema_sql=CURRENT_SCHEMA_SQL + "\n" + CHARACTER_OPERATION_HOLDS_SCHEMA_SQL,
    transforms=(),
)
CURRENT_SCHEMA_SQL = _CHARACTER_OPERATION_HOLDS_PAYLOAD.schema_sql

# Keep one derived publication per head. The head move and retirement share
# the publisher's transaction. Live-counter SQL still reads the current head.
_PREPARED_CHARACTER_RETENTION_SQL = """
DROP TRIGGER IF EXISTS prepared_character_sections_immutable_delete;
DROP TRIGGER IF EXISTS prepared_character_versions_immutable_delete;
CREATE INDEX IF NOT EXISTS prepared_character_heads_version
    ON prepared_character_heads(version_id);
CREATE TRIGGER IF NOT EXISTS prepared_character_sections_immutable_delete
    BEFORE DELETE ON prepared_character_sections
    WHEN EXISTS(SELECT 1 FROM prepared_character_heads WHERE version_id=OLD.version_id)
    BEGIN SELECT RAISE(ABORT,'Current prepared artifact versions are immutable'); END;
CREATE TRIGGER IF NOT EXISTS prepared_character_versions_immutable_delete
    BEFORE DELETE ON prepared_character_versions
    WHEN EXISTS(SELECT 1 FROM prepared_character_heads WHERE version_id=OLD.version_id)
    BEGIN SELECT RAISE(ABORT,'Current prepared artifact versions are immutable'); END;
CREATE TRIGGER IF NOT EXISTS prepared_character_heads_retire_version
    AFTER UPDATE OF version_id ON prepared_character_heads
    WHEN OLD.version_id IS NOT NULL AND OLD.version_id IS NOT NEW.version_id
        AND NOT EXISTS(SELECT 1 FROM prepared_character_heads WHERE version_id=OLD.version_id)
    BEGIN
        DELETE FROM prepared_character_sections WHERE version_id=OLD.version_id;
        DELETE FROM prepared_character_versions WHERE version_id=OLD.version_id;
    END;
"""
_PREPARED_CHARACTER_RETENTION_PAYLOAD = MigrationPayload(
    schema_sql=CURRENT_SCHEMA_SQL + "\n" + _PREPARED_CHARACTER_RETENTION_SQL,
    transforms=(
        TransformSpec(
            table=None,
            statements=(
                """DELETE FROM prepared_character_sections AS section
                WHERE NOT EXISTS (SELECT 1 FROM prepared_character_heads AS head
                                  WHERE head.version_id=section.version_id)""",
                """DELETE FROM prepared_character_versions AS version
                WHERE NOT EXISTS (SELECT 1 FROM prepared_character_heads AS head
                                  WHERE head.version_id=version.version_id)""",
            ),
        ),
    ),
)
CURRENT_SCHEMA_SQL = _PREPARED_CHARACTER_RETENTION_PAYLOAD.schema_sql

_CHARACTER_REVIEW_RECEIPTS_PAYLOAD = MigrationPayload(
    schema_sql=CURRENT_SCHEMA_SQL + "\n" + CHARACTER_REVIEW_RECEIPTS_V32_SQL,
    transforms=(),
)
CURRENT_SCHEMA_SQL = _CHARACTER_REVIEW_RECEIPTS_PAYLOAD.schema_sql


_RETIRED_ACCOUNT_COLUMN = (
    "retired_at TEXT CHECK (retired_at IS NULL OR "
    "(status = 'disabled' AND is_admin = 0 AND password_hash IS NULL))"
)
_RETIRED_ACCOUNT_SCHEMA_SQL = CURRENT_SCHEMA_SQL.replace(
    "    updated_at TEXT NOT NULL\n);\n\nCREATE TABLE IF NOT EXISTS user_preferences (",
    f"    updated_at TEXT NOT NULL,\n    {_RETIRED_ACCOUNT_COLUMN}\n);\n\n"
    "CREATE TABLE IF NOT EXISTS user_preferences (",
    1,
)
_RETIRED_ACCOUNT_PAYLOAD = MigrationPayload(
    schema_sql=_RETIRED_ACCOUNT_SCHEMA_SQL,
    transforms=(
        TransformSpec(
            "users",
            additions=(ColumnAddition("retired_at", f"ALTER TABLE users ADD COLUMN {_RETIRED_ACCOUNT_COLUMN}"),),
        ),
    ),
)
CURRENT_SCHEMA_SQL = _RETIRED_ACCOUNT_PAYLOAD.schema_sql

_MIRROR_QUEUE_INDEX_SQL = """
CREATE INDEX IF NOT EXISTS committed_source_outbox_work
ON committed_source_outbox (state, updated_at, id)
WHERE (state IN ('pending', 'retry') OR (state = 'conflict' AND object_kind = 'page'));
CREATE INDEX IF NOT EXISTS committed_source_outbox_campaign_work
ON committed_source_outbox (campaign_slug, state, updated_at, id)
WHERE (state IN ('pending', 'retry') OR (state = 'conflict' AND object_kind = 'page'));
"""
_MIRROR_QUEUE_INDEX_PAYLOAD = MigrationPayload(
    schema_sql=CURRENT_SCHEMA_SQL + "\n" + _MIRROR_QUEUE_INDEX_SQL,
    transforms=(),
)
CURRENT_SCHEMA_SQL = _MIRROR_QUEUE_INDEX_PAYLOAD.schema_sql


def _session_manager_triggers():
    """Expire the campaign's manager view when a displayed input changes."""
    sources = {
        "campaign_sessions": "SELECT {row}.campaign_slug",
        "campaign_session_articles": "SELECT {row}.campaign_slug",
        "campaign_session_article_images": (
            "SELECT campaign_slug FROM campaign_session_articles WHERE id = {row}.article_id"
        ),
        # Tools observes the active count separately; only closed messages
        # feed the retained manager log summaries.
        "campaign_session_messages": (
            "SELECT campaign_slug FROM campaign_sessions WHERE id = {row}.session_id AND status = 'closed'"
        ),
        "committed_source_current": (
            "SELECT {row}.campaign_slug WHERE {row}.object_kind IN ('config', 'page')"
        ),
        "committed_source_admission": (
            "SELECT {row}.campaign_slug WHERE {row}.object_kind IN ('config', 'page')"
        ),
        "campaign_rules_selections": "SELECT {row}.campaign_slug",
        "campaign_visibility_settings": "SELECT {row}.campaign_slug",
    }
    for table, source in sources.items():
        for action, rows in (("insert", ("NEW",)), ("update", ("NEW", "OLD")), ("delete", ("OLD",))):
            name = f"session_manager_revision_{table}_{action}"
            affected_campaigns = " UNION ".join(source.format(row=row) for row in rows)
            yield name, f"""CREATE TRIGGER IF NOT EXISTS {name} AFTER {action.upper()} ON {table}
BEGIN
    INSERT INTO campaign_session_manager_revisions (campaign_slug, token)
    SELECT campaign_slug, lower(hex(randomblob(16)))
    FROM ({affected_campaigns}) AS affected
    WHERE true
    ON CONFLICT(campaign_slug) DO UPDATE SET token = excluded.token;
END;"""


SESSION_MANAGER_TRIGGER_NAMES, _session_manager_trigger_sql = zip(*_session_manager_triggers())
SESSION_MANAGER_REVISION_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS campaign_session_manager_revisions (
    campaign_slug TEXT PRIMARY KEY,
    token TEXT NOT NULL
);
"""
_SESSION_MANAGER_REVISION_SQL = SESSION_MANAGER_REVISION_TABLE_SQL + """INSERT OR IGNORE INTO campaign_session_manager_revisions (campaign_slug, token)
SELECT campaign_slug, lower(hex(randomblob(16)))
FROM (
    SELECT campaign_slug FROM campaign_sessions
    UNION SELECT campaign_slug FROM campaign_session_articles
);
""" + "\n".join(_session_manager_trigger_sql)
_SESSION_MANAGER_REVISION_PAYLOAD = MigrationPayload(
    schema_sql=CURRENT_SCHEMA_SQL + "\n" + _SESSION_MANAGER_REVISION_SQL,
    transforms=(),
)
CURRENT_SCHEMA_SQL = _SESSION_MANAGER_REVISION_PAYLOAD.schema_sql

from .prepared_character_schema import PREPARED_MECHANICS_EPOCH_SCHEMA_SQL
_PREPARED_MECHANICS_EPOCH_PAYLOAD = MigrationPayload(
    schema_sql=CURRENT_SCHEMA_SQL + "\n" + PREPARED_MECHANICS_EPOCH_SCHEMA_SQL,
    transforms=(),
)
CURRENT_SCHEMA_SQL = _PREPARED_MECHANICS_EPOCH_PAYLOAD.schema_sql

from .character_item_receipts import ITEM_ACTION_RECEIPTS_V37_SQL, MIGRATION_NAME as _ITEM_RECEIPT_MIGRATION_NAME
_ITEM_RECEIPT_PAYLOAD = MigrationPayload(
    schema_sql=CURRENT_SCHEMA_SQL + "\n" + ITEM_ACTION_RECEIPTS_V37_SQL,
    transforms=(),
    data_backfill=_ITEM_RECEIPT_MIGRATION_NAME,
)
CURRENT_SCHEMA_SQL = _ITEM_RECEIPT_PAYLOAD.schema_sql

_ACCOUNT_ATTRIBUTION_INDEX_SQL = """
CREATE INDEX IF NOT EXISTS idx_auth_audit_actor
ON auth_audit_log(actor_user_id) WHERE actor_user_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_auth_audit_target
ON auth_audit_log(target_user_id) WHERE target_user_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_session_messages_author
ON campaign_session_messages(author_user_id) WHERE author_user_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_session_messages_player_recipient
ON campaign_session_messages(recipient_user_id)
WHERE recipient_scope = 'player' AND recipient_user_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_committed_source_generations_actor
ON committed_source_generations(actor_user_id) WHERE actor_user_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_committed_source_publications_actor
ON committed_source_publications(actor_user_id) WHERE actor_user_id IS NOT NULL;
"""
_ACCOUNT_ATTRIBUTION_INDEX_PAYLOAD = MigrationPayload(
    schema_sql=CURRENT_SCHEMA_SQL + "\n" + _ACCOUNT_ATTRIBUTION_INDEX_SQL,
    transforms=(),
)
CURRENT_SCHEMA_SQL = _ACCOUNT_ATTRIBUTION_INDEX_PAYLOAD.schema_sql

_SESSION_PASSIVE_SCORE_SQL = """
CREATE TABLE IF NOT EXISTS prepared_session_passive_scores (
    campaign_slug TEXT NOT NULL,
    character_slug TEXT NOT NULL,
    input_digest TEXT NOT NULL CHECK(length(input_digest)=64),
    payload_json TEXT NOT NULL CHECK(length(CAST(payload_json AS BLOB))<=16384),
    signature TEXT NOT NULL CHECK(length(signature)=64),
    PRIMARY KEY(campaign_slug,character_slug),
    FOREIGN KEY(campaign_slug,character_slug)
        REFERENCES character_state(campaign_slug,character_slug) ON DELETE CASCADE
);
"""
_SESSION_PASSIVE_SCORE_PAYLOAD = MigrationPayload(
    schema_sql=CURRENT_SCHEMA_SQL + "\n" + _SESSION_PASSIVE_SCORE_SQL,
    transforms=(),
)
CURRENT_SCHEMA_SQL = _SESSION_PASSIVE_SCORE_PAYLOAD.schema_sql

MIGRATIONS: tuple[Migration, ...] = (
    Migration(1, _BASELINE_NAME, _BASELINE_CHECKSUM, _BASELINE_PAYLOAD),
    Migration(
        2,
        _PLAYER_WIKI_RECONCILIATION_NAME,
        _PLAYER_WIKI_RECONCILIATION_CHECKSUM,
        _PLAYER_WIKI_RECONCILIATION_PAYLOAD,
    ),
    Migration(
        3,
        _PLAYER_WIKI_DELETION_RECONCILIATION_NAME,
        _PLAYER_WIKI_DELETION_RECONCILIATION_CHECKSUM,
        _PLAYER_WIKI_DELETION_RECONCILIATION_PAYLOAD,
    ),
    Migration(
        4,
        _CHARACTER_RECONCILIATION_NAME,
        _CHARACTER_RECONCILIATION_CHECKSUM,
        _CHARACTER_RECONCILIATION_PAYLOAD,
    ),
    Migration(
        5,
        _CHARACTER_RECONCILIATION_UPDATES_NAME,
        _CHARACTER_RECONCILIATION_UPDATES_CHECKSUM,
        _CHARACTER_RECONCILIATION_UPDATES_PAYLOAD,
    ),
    Migration(
        6,
        _CHARACTER_REIMPORT_RECONCILIATION_NAME,
        _CHARACTER_REIMPORT_RECONCILIATION_CHECKSUM,
        _CHARACTER_REIMPORT_RECONCILIATION_PAYLOAD,
    ),
    Migration(
        7,
        _CHARACTER_CONTENT_API_UPDATE_RECONCILIATION_NAME,
        _CHARACTER_CONTENT_API_UPDATE_RECONCILIATION_CHECKSUM,
        _CHARACTER_CONTENT_API_UPDATE_RECONCILIATION_PAYLOAD,
    ),
    Migration(
        8,
        _CHARACTER_PORTRAIT_RECONCILIATION_NAME,
        _CHARACTER_PORTRAIT_RECONCILIATION_CHECKSUM,
        _CHARACTER_PORTRAIT_RECONCILIATION_PAYLOAD,
    ),
    Migration(
        9,
        _CHARACTER_DELETION_RECONCILIATION_NAME,
        _CHARACTER_DELETION_RECONCILIATION_CHECKSUM,
        _CHARACTER_DELETION_RECONCILIATION_PAYLOAD,
    ),
    Migration(
        10,
        _CAMPAIGN_ENCOUNTER_PRESETS_NAME,
        _CAMPAIGN_ENCOUNTER_PRESETS_CHECKSUM,
        _CAMPAIGN_ENCOUNTER_PRESETS_PAYLOAD,
    ),
    Migration(
        11,
        _CHARACTER_UPDATE_APPLY_NAME,
        _CHARACTER_UPDATE_APPLY_CHECKSUM,
        _CHARACTER_UPDATE_APPLY_PAYLOAD,
    ),
    Migration(
        12,
        _NPC_RECHARGE_METADATA_NAME,
        _NPC_RECHARGE_METADATA_CHECKSUM,
        _NPC_RECHARGE_METADATA_PAYLOAD,
    ),
    Migration(
        13,
        _CAMPAIGN_SESSION_CLOSEOUTS_NAME,
        _CAMPAIGN_SESSION_CLOSEOUTS_CHECKSUM,
        _CAMPAIGN_SESSION_CLOSEOUTS_PAYLOAD,
    ),
    Migration(14, "0014_systems_revision", _SYSTEMS_REVISION_CHECKSUM, _SYSTEMS_REVISION_PAYLOAD),
    Migration(15, "0015_committed_source_authority", _COMMITTED_SOURCE_CHECKSUM, _COMMITTED_SOURCE_PAYLOAD),
    Migration(16, "0016_committed_page_images", _COMMITTED_IMAGE_CHECKSUM, _COMMITTED_IMAGE_PAYLOAD),
    Migration(17, "0017_committed_character_portraits", _COMMITTED_CHARACTER_PORTRAIT_CHECKSUM,
              _COMMITTED_CHARACTER_PORTRAIT_PAYLOAD),
    Migration(18, "0018_committed_source_activation", _COMMITTED_ACTIVATION_V18_CHECKSUM,
              _COMMITTED_ACTIVATION_V18_PAYLOAD),
    Migration(19, "0019_prepared_character_reads", _PREPARED_READS_CHECKSUM,
              _PREPARED_READS_PAYLOAD),
    Migration(20, "0020_prepared_character_live_counters", _PREPARED_LIVE_CHECKSUM,
              _PREPARED_LIVE_PAYLOAD),
    Migration(21, "0021_prepared_character_avatar_lifecycle", _PREPARED_AVATAR_CHECKSUM,
              _PREPARED_AVATAR_PAYLOAD),
    Migration(22, "0022_prepared_character_resource_counters", _PREPARED_RESOURCE_CHECKSUM,
              _PREPARED_RESOURCE_PAYLOAD),
    Migration(23, "0023_prepared_character_resource_correlations", _PREPARED_RESOURCE_V2_CHECKSUM,
              _PREPARED_RESOURCE_V2_PAYLOAD),
    Migration(24, "0024_prepared_character_live_player_notes", _PREPARED_NOTES_CHECKSUM,
              _PREPARED_NOTES_PAYLOAD),
    Migration(25, "0025_prepared_character_conflict_independent_seeds", _PREPARED_TRIGGER_REPAIR_CHECKSUM,
              _PREPARED_TRIGGER_REPAIR_PAYLOAD),
    Migration(26, "0026_prepared_character_single_walk_duplicate_keys", _PREPARED_DUPLICATE_KEY_CHECKSUM,
              _PREPARED_DUPLICATE_KEY_PAYLOAD),
    Migration(27, "0027_campaign_rules_settings", "3d129155bfe1e9a869e8773ce9a01d40967a1e06b7734b8600a1023ffc3439c7", _CAMPAIGN_RULES_SETTINGS_PAYLOAD),
    Migration(
        28, "0028_native_edit_audit_journal",
        "7e71cf09ca6ef8047dc9f4033ff30002c0aefa6eb5ad28cec90899a321a5471c",
        _NATIVE_EDIT_AUDIT_JOURNAL_PAYLOAD,
    ),
    Migration(
        29, "0029_prepared_character_journal_triggers",
        "25aaccdd5741343cc441a8757abb3a62e92e07908dab8c9bf7c9350608631131",
        _PREPARED_CHARACTER_JOURNAL_TRIGGERS_PAYLOAD,
    ),
    Migration(
        30, "0030_character_operation_holds",
        "05d2de75bcaf09066b2b8059e9144fd7d677468c5757fa7463180dbd2291e5b8",
        _CHARACTER_OPERATION_HOLDS_PAYLOAD,
    ),
    Migration(
        31, "0031_prepared_character_retention",
        "e377e0925abfd197c05d04ce02791c667f7662c3e76f8a470eda112e182e8d6b",
        _PREPARED_CHARACTER_RETENTION_PAYLOAD,
    ),
    Migration(
        32, "0032_character_review_receipts",
        "8b822fd572b47c49a5b9572c2d14b01a8ad9ea901bda6741014c5c67f9c35281",
        _CHARACTER_REVIEW_RECEIPTS_PAYLOAD,
    ),
    Migration(33, "0033_retired_account_attribution", "e0ce5d2f0ab9ca77d4d7a6b7b0737eee168ec64403087f00322e106978a24931", _RETIRED_ACCOUNT_PAYLOAD),
    Migration(
        34, "0034_committed_mirror_queue_indexes",
        "2ed824eea701f29db00a2ceeca1c777b5c593bab7e6673efcbb7255ca1e174f0",
        _MIRROR_QUEUE_INDEX_PAYLOAD,
    ),
    Migration(
        35, "0035_session_manager_revisions",
        "6ba2f76ba75ae9399b8da23faca6da8ab176691103725c1ad554cb49e36dcd59",
        _SESSION_MANAGER_REVISION_PAYLOAD,
    ),
    Migration(
        36, "0036_prepared_mechanics_epochs",
        "f85838534138a3f7b31da2a3d04bf5f94404469e2a2187019a7f911701752d31",
        _PREPARED_MECHANICS_EPOCH_PAYLOAD,
    ),
    Migration(37, _ITEM_RECEIPT_MIGRATION_NAME, "4852ad3e6a367bbcecb7ed8e19dbd914062f61d14bc49179966c563b12311742", _ITEM_RECEIPT_PAYLOAD),
    Migration(
        38, "0038_account_attribution_indexes",
        "b495590f4d639bc49b034f043931b5602a70240ff74701edf4b5904997aedf22",
        _ACCOUNT_ATTRIBUTION_INDEX_PAYLOAD,
    ),
    Migration(39, "0039_prepared_session_passive_scores",
        "bb6c645cb053efce37d3e4e8e1472f045111af7994c22cd7ae577d7eb5f15835", _SESSION_PASSIVE_SCORE_PAYLOAD),
)

_LARGE_BUILT_IN_SCHEMA_PROGRAMS = frozenset(
    migration.payload.schema_sql for migration in MIGRATIONS
    if len(migration.payload.schema_sql) > _SQL_SPLIT_CACHE_MAX_CHARS
)


@dataclass(frozen=True)
class MigrationLedgerInspection:
    ledger_exists: bool
    applied_version: int
    current_version: int
    is_current: bool


_PREPARATION_REGISTRY_VALIDATION = ContextVar("preparation_registry_validation", default=None)


@contextmanager
def preparation_registry_validation():
    """Share validation of the built-in migration definitions for one offline operation."""
    token = _PREPARATION_REGISTRY_VALIDATION.set((None, None))
    try:
        yield
    finally:
        _PREPARATION_REGISTRY_VALIDATION.reset(token)


def inspect_migration_ledger(
    connection: sqlite3.Connection,
    *,
    schema_sql: str = CURRENT_SCHEMA_SQL,
    registry: Sequence[Migration] = MIGRATIONS,
) -> MigrationLedgerInspection:
    """Inspect registry and ledger state without creating locks, tables, or files."""

    built_in = registry is MIGRATIONS and schema_sql is CURRENT_SCHEMA_SQL
    migrations = tuple(registry)
    if built_in and has_request_context():
        current_request = request._get_current_object()
        validated = getattr(current_request, "_cpw_validated_migration_registry", None)
        if (
            validated is None
            or validated[0] is not registry
            or validated[1] is not schema_sql
        ):
            validate_migration_registry(migrations, schema_sql=schema_sql)
            current_request._cpw_validated_migration_registry = (registry, schema_sql)
    elif built_in and (validated := _PREPARATION_REGISTRY_VALIDATION.get()) is not None:
        if validated[0] is not registry or validated[1] is not schema_sql:
            validate_migration_registry(migrations, schema_sql=schema_sql)
            _PREPARATION_REGISTRY_VALIDATION.set((registry, schema_sql))
    else:
        validate_migration_registry(migrations, schema_sql=schema_sql)
    ledger_exists = _migration_ledger_exists(connection)
    ledger_rows = _read_and_validate_ledger(connection, migrations)
    applied_version = int(ledger_rows[-1][0]) if ledger_rows else 0
    current_version = migrations[-1].version if migrations else 0
    return MigrationLedgerInspection(
        ledger_exists=ledger_exists,
        applied_version=applied_version,
        current_version=current_version,
        is_current=ledger_exists and applied_version == current_version,
    )


def run_migrations(
    connection: sqlite3.Connection,
    *,
    database_path: Path,
    schema_sql: str,
    registry: Sequence[Migration] = MIGRATIONS,
    hooks: MigrationHooks | None = None,
    snapshotter: Callable[..., SQLiteSnapshotEvidence] = snapshot_sqlite_database,
) -> MigrationResult:
    """Validate, snapshot when needed, and apply an ordered migration prefix."""

    migrations = tuple(registry)
    validate_migration_registry(migrations, schema_sql=schema_sql)
    database_path = Path(database_path)
    with _migration_lock(database_path):
        return _run_migrations_locked(
            connection,
            database_path=database_path,
            migrations=migrations,
            hooks=hooks,
            snapshotter=snapshotter,
        )


def _run_migrations_locked(
    connection: sqlite3.Connection,
    *,
    database_path: Path,
    migrations: tuple[Migration, ...],
    hooks: MigrationHooks | None,
    snapshotter: Callable[..., SQLiteSnapshotEvidence],
) -> MigrationResult:
    ledger_rows = _read_and_validate_ledger(connection, migrations)
    from_version = int(ledger_rows[-1][0]) if ledger_rows else 0
    pending = migrations[from_version:]
    latest_version = migrations[-1].version if migrations else 0

    if not pending:
        return MigrationResult(
            from_version=from_version,
            to_version=from_version,
            applied_versions=(),
            applied_names=(),
            backup_evidence=None,
            no_op=True,
        )

    if connection.in_transaction:
        raise MigrationError("Migrations require a connection with no active transaction.")

    backup_evidence = None
    if _has_application_schema(connection):
        storage_evidence = collect_migration_storage_evidence(
            connection,
            database_path,
        )
        backup_dir = _migration_backup_dir(database_path)
        _validate_migration_backup_root(
            database_path,
            backup_dir,
            storage_evidence=storage_evidence,
            require_complete=False,
        )
        ensure_migration_free_space(
            database_path.parent,
            required_free_bytes=storage_evidence.sizing.pre_required_free_bytes,
        )
        backup_path = _next_backup_path(database_path, from_version, latest_version)
        _validate_migration_backup_root(
            database_path,
            backup_dir,
            storage_evidence=storage_evidence,
            require_complete=True,
        )
        backup_evidence = snapshotter(
            source_path=database_path,
            destination_path=backup_path,
        )
        _validate_published_migration_snapshot(
            backup_path,
            backup_evidence,
            storage_evidence=storage_evidence,
        )
        _validate_migration_backup_root(
            database_path,
            backup_dir,
            storage_evidence=storage_evidence,
            require_complete=True,
        )
        ensure_migration_free_space(
            backup_dir,
            required_free_bytes=storage_evidence.sizing.post_required_free_bytes,
        )

    hooks = hooks or MigrationHooks()
    context = MigrationContext(connection, hooks=hooks)
    applied_versions: list[int] = []
    applied_names: list[str] = []
    try:
        connection.execute("BEGIN IMMEDIATE")
        context.execute(
            """
            CREATE TABLE IF NOT EXISTS schema_migrations (
                version INTEGER PRIMARY KEY,
                name TEXT NOT NULL UNIQUE,
                checksum TEXT NOT NULL,
                applied_at TEXT NOT NULL
            )
            """
        )
        for migration in pending:
            if hooks.before_migration is not None:
                hooks.before_migration(migration.version, migration.name)
            _apply_payload(context, migration.payload)
            if hooks.before_ledger_insert is not None:
                hooks.before_ledger_insert(migration.version, migration.name)
            context.execute(
                """
                INSERT INTO schema_migrations (version, name, checksum, applied_at)
                VALUES (?, ?, ?, ?)
                """,
                (
                    migration.version,
                    migration.name,
                    migration.checksum,
                    datetime.now(UTC).isoformat(timespec="seconds"),
                ),
            )
            if hooks.after_ledger_insert is not None:
                hooks.after_ledger_insert(migration.version, migration.name)
            applied_versions.append(migration.version)
            applied_names.append(migration.name)
        connection.commit()
    except BaseException as exc:
        connection.rollback()
        if _is_storage_exhaustion(exc):
            raise MigrationError(
                "Migration could not complete because storage became unavailable."
            ) from exc
        raise

    return MigrationResult(
        from_version=from_version,
        to_version=applied_versions[-1],
        applied_versions=tuple(applied_versions),
        applied_names=tuple(applied_names),
        backup_evidence=backup_evidence,
        no_op=False,
    )


def validate_migration_registry(
    registry: Sequence[Migration],
    *,
    schema_sql: str,
) -> None:
    registry = tuple(registry)
    versions = [migration.version for migration in registry]
    names = [migration.name for migration in registry]
    if len(versions) != len(set(versions)):
        raise MigrationError("Migration registry contains duplicate versions.")
    if len(names) != len(set(names)):
        raise MigrationError("Migration registry contains duplicate names.")
    if versions != list(range(1, len(registry) + 1)):
        raise MigrationError("Migration registry versions must be ordered and gap-free from version 1.")
    for migration in registry:
        if not migration.name or not migration.name.startswith(f"{migration.version:04d}_"):
            raise MigrationError(f"Migration {migration.version} has an invalid name.")
        if _CHECKSUM_PATTERN.fullmatch(migration.checksum) is None:
            raise MigrationError(f"Migration {migration.version} has an invalid checksum.")
        expected_checksum = calculate_migration_checksum(migration.payload)
        if migration.checksum != expected_checksum:
            raise MigrationError(
                f"Migration {migration.version} checksum does not match its executable payload."
            )
    if registry and schema_sql != registry[-1].payload.schema_sql:
        raise MigrationError("Current schema does not match the latest executable migration payload.")


def calculate_migration_checksum(payload: MigrationPayload) -> str:
    canonical_payload = {
        "schema_statements": _split_sql_statements(payload.schema_sql),
        "transforms": [asdict(spec) for spec in payload.transforms],
    }
    if payload.data_backfill is not None:
        canonical_payload["data_backfill"] = payload.data_backfill
    encoded = json.dumps(
        canonical_payload,
        ensure_ascii=True,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


@contextmanager
def _migration_lock(database_path: Path, *, timeout_seconds: float = 30.0):
    lock_path = Path(f"{database_path}.migration.lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    lock_file = lock_path.open("a+b")
    acquired = False
    deadline = time.monotonic() + timeout_seconds
    try:
        while not acquired:
            try:
                _try_acquire_file_lock(lock_file)
                acquired = True
            except OSError as exc:
                if time.monotonic() >= deadline:
                    raise MigrationError(
                        "Timed out waiting for the database migration lock."
                    ) from exc
                time.sleep(0.025)
        _normalize_lock_file_under_lock(lock_file)
        yield
    finally:
        if acquired:
            _release_file_lock(lock_file)
        lock_file.close()


def _normalize_lock_file_under_lock(lock_file) -> None:
    lock_file.seek(0, os.SEEK_END)
    byte_count = lock_file.tell()
    if byte_count == 1:
        return
    if byte_count == 0:
        lock_file.write(b"\0")
    else:
        lock_file.truncate(1)
    lock_file.flush()
    os.fsync(lock_file.fileno())


def _try_acquire_file_lock(lock_file) -> None:
    lock_file.seek(0)
    if os.name == "nt":
        import msvcrt

        msvcrt.locking(lock_file.fileno(), msvcrt.LK_NBLCK, 1)
        return

    try_posix_file_lock(lock_file, shared=False)


def _release_file_lock(lock_file) -> None:
    lock_file.seek(0)
    if os.name == "nt":
        import msvcrt

        msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)
        return

    release_posix_file_lock(lock_file)


def _read_and_validate_ledger(
    connection: sqlite3.Connection,
    registry: tuple[Migration, ...],
) -> list[tuple[int, str, str]]:
    if not _migration_ledger_exists(connection):
        return []
    _validate_ledger_schema(connection)
    try:
        raw_rows = connection.execute(
            "SELECT version, name, checksum FROM schema_migrations ORDER BY version"
        ).fetchall()
    except sqlite3.Error as exc:
        raise MigrationError("The schema_migrations ledger is malformed.") from exc

    try:
        rows = [(int(row[0]), str(row[1]), str(row[2])) for row in raw_rows]
    except (TypeError, ValueError) as exc:
        raise MigrationError("The schema_migrations ledger contains invalid values.") from exc
    versions = [row[0] for row in rows]
    if versions != list(range(1, len(rows) + 1)):
        raise MigrationError("The schema_migrations ledger is unknown or contains a gap.")
    if rows and rows[-1][0] > len(registry):
        raise MigrationError("The database was migrated by a newer application version.")
    for version, name, checksum in rows:
        expected = registry[version - 1]
        if name != expected.name:
            raise MigrationError(f"Migration {version} name does not match the application registry.")
        if checksum != expected.checksum:
            raise MigrationError(f"Migration {version} checksum does not match the application registry.")
    return rows


def _migration_ledger_exists(connection: sqlite3.Connection) -> bool:
    table_row = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'schema_migrations'"
    ).fetchone()
    return table_row is not None


def _validate_ledger_schema(connection: sqlite3.Connection) -> None:
    columns = connection.execute("PRAGMA table_info(schema_migrations)").fetchall()
    shape = [
        (
            str(row[1]),
            str(row[2]).upper(),
            int(row[3]),
            int(row[5]),
        )
        for row in columns
    ]
    expected = [
        ("version", "INTEGER", 0, 1),
        ("name", "TEXT", 1, 0),
        ("checksum", "TEXT", 1, 0),
        ("applied_at", "TEXT", 1, 0),
    ]
    if shape != expected:
        raise MigrationError("The schema_migrations ledger schema is not authoritative.")
    has_unique_name = False
    for index_row in connection.execute("PRAGMA index_list(schema_migrations)").fetchall():
        if not int(index_row[2]):
            continue
        index_name = str(index_row[1])
        index_columns = [
            str(row[2])
            for row in connection.execute(f"PRAGMA index_info('{index_name}')").fetchall()
        ]
        if index_columns == ["name"]:
            has_unique_name = True
            break
    if not has_unique_name:
        raise MigrationError("The schema_migrations ledger name constraint is missing.")


def _has_application_schema(connection: sqlite3.Connection) -> bool:
    row = connection.execute(
        """
        SELECT 1
        FROM sqlite_master
        WHERE type = 'table'
          AND name NOT LIKE 'sqlite_%'
          AND name <> 'schema_migrations'
        LIMIT 1
        """
    ).fetchone()
    return row is not None


def _migration_backup_dir(database_path: Path) -> Path:
    return database_path.parent / "migration-backups" / database_path.stem


def _validate_migration_backup_root(
    database_path: Path,
    backup_dir: Path,
    *,
    storage_evidence: SQLiteMigrationStorageEvidence,
    require_complete: bool,
) -> None:
    error = "Migration backup storage is not a safe same-device directory."
    try:
        database_stat = database_path.lstat()
        if (
            not stat.S_ISREG(database_stat.st_mode)
            or _is_reparse_stat(database_stat)
            or int(database_stat.st_dev) != storage_evidence.source_device
            or int(database_stat.st_ino) != storage_evidence.source_inode
        ):
            raise MigrationError(error)

        database_parent = Path(os.path.abspath(database_path.parent))
        current = Path(database_parent.anchor)
        anchor_stat = current.lstat()
        if (
            not stat.S_ISDIR(anchor_stat.st_mode)
            or stat.S_ISLNK(anchor_stat.st_mode)
            or _is_reparse_stat(anchor_stat)
        ):
            raise MigrationError(error)
        for component in database_parent.parts[1:]:
            current = current / component
            current_stat = current.lstat()
            if (
                not stat.S_ISDIR(current_stat.st_mode)
                or stat.S_ISLNK(current_stat.st_mode)
                or _is_reparse_stat(current_stat)
            ):
                raise MigrationError(error)

        expected_backup_dir = _migration_backup_dir(database_path)
        if Path(os.path.abspath(backup_dir)) != Path(
            os.path.abspath(expected_backup_dir)
        ):
            raise MigrationError(error)
        for candidate in (
            database_path.parent,
            database_path.parent / "migration-backups",
            backup_dir,
        ):
            try:
                candidate_stat = candidate.lstat()
            except FileNotFoundError:
                if require_complete or candidate == database_path.parent:
                    raise MigrationError(error) from None
                break
            if (
                not stat.S_ISDIR(candidate_stat.st_mode)
                or stat.S_ISLNK(candidate_stat.st_mode)
                or _is_reparse_stat(candidate_stat)
                or int(candidate_stat.st_dev) != storage_evidence.source_device
            ):
                raise MigrationError(error)
    except MigrationError:
        raise
    except (OSError, RuntimeError, ValueError) as exc:
        raise MigrationError(error) from exc


def _validate_published_migration_snapshot(
    backup_path: Path,
    backup_evidence: SQLiteSnapshotEvidence,
    *,
    storage_evidence: SQLiteMigrationStorageEvidence,
) -> None:
    error = "Migration backup publication could not be verified safely."
    try:
        backup_stat = backup_path.lstat()
        if (
            not stat.S_ISREG(backup_stat.st_mode)
            or _is_reparse_stat(backup_stat)
            or int(backup_stat.st_dev) != storage_evidence.source_device
            or int(backup_stat.st_ino) == storage_evidence.source_inode
            or int(getattr(backup_stat, "st_nlink", 1)) != 1
            or isinstance(backup_evidence.byte_count, bool)
            or not isinstance(backup_evidence.byte_count, int)
            or backup_evidence.byte_count < 1
            or int(backup_stat.st_size) != backup_evidence.byte_count
            or Path(os.path.abspath(backup_evidence.final_path))
            != Path(os.path.abspath(backup_path))
            or backup_evidence.integrity_check != ("ok",)
            or backup_evidence.foreign_key_violations
        ):
            raise MigrationError(error)
    except MigrationError:
        raise
    except (AttributeError, OSError, TypeError, ValueError) as exc:
        raise MigrationError(error) from exc


def _is_reparse_stat(value: os.stat_result) -> bool:
    return bool(int(getattr(value, "st_file_attributes", 0)) & 0x400)


def _is_storage_exhaustion(exc: BaseException) -> bool:
    if isinstance(exc, sqlite3.Error):
        error_code = getattr(exc, "sqlite_errorcode", None)
        if isinstance(error_code, int) and error_code & 0xFF == sqlite3.SQLITE_FULL:
            return True
        message = str(exc).lower()
        return "database or disk is full" in message or "disk full" in message
    if isinstance(exc, OSError):
        return exc.errno in {errno.ENOSPC, getattr(errno, "EDQUOT", -1)}
    return False


def _next_backup_path(database_path: Path, from_version: int, to_version: int) -> Path:
    backup_dir = _migration_backup_dir(database_path)
    backup_dir.mkdir(parents=True, exist_ok=True)
    base_name = f"pre-migration-v{from_version:04d}-to-v{to_version:04d}.sqlite3"
    candidate = backup_dir / base_name
    suffix = 1
    while candidate.exists():
        candidate = backup_dir / f"{Path(base_name).stem}.{suffix}.sqlite3"
        suffix += 1
    return candidate


def _apply_payload(context: MigrationContext, payload: MigrationPayload) -> None:
    for statement in _split_sql_statements(payload.schema_sql):
        context.execute(statement)
    for transform in payload.transforms:
        _apply_transform(context, transform)
    if payload.data_backfill is not None:
        if payload.data_backfill != _ITEM_RECEIPT_MIGRATION_NAME:
            raise MigrationError(f"Unknown migration data backfill: {payload.data_backfill}")
        from .character_item_receipts import backfill_item_receipt_locators_v37
        backfill_item_receipt_locators_v37(context)


def _apply_transform(context: MigrationContext, transform: TransformSpec) -> None:
    columns: set[str] = set()
    if transform.table is not None:
        columns = _columns(context, transform.table)
        if transform.skip_when_table_missing and not columns:
            return
        if transform.current_schema_tokens:
            create_sql = _table_create_sql(context, transform.table)
            if all(token in create_sql for token in transform.current_schema_tokens):
                return

    for addition in transform.additions:
        if addition.name in columns:
            continue
        context.execute(addition.sql)
        columns.add(addition.name)
        for statement in addition.after_add_statements:
            context.execute(statement)

    for statement in transform.statements:
        context.execute(statement)


def _split_sql_statements(sql_script: str) -> tuple[str, ...]:
    # Keep the size limit for caller-supplied SQL. Larger built-in programs
    # are a fixed set, and registry checks need their statements on every request.
    if (
        type(sql_script) is str
        and (len(sql_script) <= _SQL_SPLIT_CACHE_MAX_CHARS or sql_script in _LARGE_BUILT_IN_SCHEMA_PROGRAMS)
        and type(sqlite3) is ModuleType
        and sqlite3 is _NATIVE_SQLITE_MODULE
        and vars(sqlite3).get("complete_statement") is _NATIVE_COMPLETE_STATEMENT
    ):
        return _cached_split_sql_statements(sql_script)
    return _parse_sql_statements(sql_script)


@lru_cache(maxsize=32 + len(_LARGE_BUILT_IN_SCHEMA_PROGRAMS))
def _cached_split_sql_statements(sql_script: str) -> tuple[str, ...]:
    # No mutable bindings or database facts participate in the cached producer.
    return _parse_sql_statements(sql_script, _NATIVE_COMPLETE_STATEMENT)


def _parse_sql_statements(
    sql_script: str,
    native_complete_statement: Callable[[str], bool] | None = None,
) -> tuple[str, ...]:
    statements: list[str] = []
    buffer = ""
    for line in sql_script.splitlines(keepends=True):
        buffer += line
        if (
            sqlite3.complete_statement(buffer)
            if native_complete_statement is None
            else native_complete_statement(buffer)
        ):
            statement = buffer.strip()
            if statement:
                statements.append(statement)
            buffer = ""
    if buffer.strip():
        raise MigrationError("Schema contains an incomplete SQL statement.")
    return tuple(statements)


def _columns(context: MigrationContext, table: str) -> set[str]:
    return {
        str(row["name"] if isinstance(row, sqlite3.Row) else row[1])
        for row in context.connection.execute(f"PRAGMA table_info({table})").fetchall()
    }


def _table_create_sql(context: MigrationContext, table: str) -> str:
    row = context.connection.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?",
        (table,),
    ).fetchone()
    if row is None:
        return ""
    return str(row["sql"] if isinstance(row, sqlite3.Row) else row[0] or "")
