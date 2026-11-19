"""Prepared public campaign facts; never an actor permission or auth verdict.

The worker proves campaign health using the ordinary repository contract after
source changes. Request reads select one current, detached JSON summary only.
"""
from __future__ import annotations

import json
import sqlite3

from flask import has_request_context

from .prepared_character_schema import owned_write
from .prepared_character_signing import (producer_identity_available, recipe_identity,
                                         summary_signature, verify_summary)


RECIPE_VERSION = "prepared-campaign-v2-directory"
PREPARED_CAMPAIGN_SCHEMA_SQL = """CREATE TABLE IF NOT EXISTS prepared_campaign_summaries (
    campaign_slug TEXT PRIMARY KEY NOT NULL,
    input_token TEXT NOT NULL,
    summary_json TEXT NOT NULL,
    signature TEXT NOT NULL CHECK(length(signature)=64),
    published_at INTEGER NOT NULL
);
"""
_MAX_SUMMARY_BYTES = 128 * 1024
_TOKEN_SQL = """json_array(?,global_epoch.token,campaign_epoch.token,
    activation.activated,activation.activated_at,activation.coverage_version,activation.schema_version,
    (SELECT schema_version FROM pragma_schema_version),config.revision)"""
_CURRENT_FROM = """
    FROM main.prepared_character_campaign_epochs AS campaign_epoch
    JOIN main.prepared_character_global_epoch AS global_epoch
      ON global_epoch.singleton=1 AND global_epoch.schema_version=1
    JOIN main.committed_source_activation AS activation
      ON activation.singleton=1 AND activation.activated=1
      AND activation.coverage_version=1 AND activation.schema_version=18
    JOIN main.committed_source_current AS config
      ON config.campaign_slug=campaign_epoch.campaign_slug
      AND config.object_kind='config' AND config.object_ref=''
    JOIN main.committed_source_generations AS generation
      ON generation.campaign_slug=config.campaign_slug
      AND generation.object_kind=config.object_kind AND generation.object_ref=config.object_ref
      AND generation.revision=config.revision AND generation.tombstone=0
    JOIN main.committed_source_admission AS admission
      ON admission.campaign_slug=config.campaign_slug
      AND admission.object_kind=config.object_kind AND admission.object_ref=config.object_ref
      AND admission.status='admitted' AND admission.revision=config.revision
"""
_TARGET = " WHERE campaign_epoch.campaign_slug=?"


def _missing_schema(exc):
    return "no such table" in str(exc) or "no such column" in str(exc)


def install_schema(db):
    """Standalone helper; application startup uses the registered migration."""
    with owned_write(db):
        required = {"prepared_character_global_epoch", "prepared_character_campaign_epochs"}
        present = {row[0] for row in db.execute(
            "SELECT name FROM main.sqlite_schema WHERE type='table'").fetchall()}
        if not required <= present:
            raise RuntimeError("Install prepared-character storage before campaign summaries.")
        db.execute(PREPARED_CAMPAIGN_SCHEMA_SQL)


def campaign_token(db, campaign) -> str | None:
    """Read only bounded activation/config/epoch metadata from one snapshot."""
    producer = recipe_identity(RECIPE_VERSION)
    if producer is None:
        return None
    try:
        row = db.execute("SELECT " + _TOKEN_SQL + _CURRENT_FROM + _TARGET,
            (producer, campaign)).fetchone()
    except sqlite3.OperationalError as exc:
        if _missing_schema(exc):
            return None
        raise
    return str(row[0]) if row is not None else None


def read_summary(db, campaign) -> dict | None:
    """One SQL snapshot, selected JSON only; stale/missing is explicitly None.

    A current summary with exists=False represents the ordinary repository's
    missing-campaign result. None represents unprepared/unavailable inputs.
    """
    producer = recipe_identity(RECIPE_VERSION)
    if producer is None:
        return None
    try:
        row = db.execute("SELECT summary.summary_json,summary.signature,summary.input_token " + _CURRENT_FROM + """
            JOIN main.prepared_campaign_summaries AS summary
              ON summary.campaign_slug=campaign_epoch.campaign_slug
            """ + _TARGET + " AND summary.input_token=" + _TOKEN_SQL,
            (campaign, producer)).fetchone()
    except sqlite3.OperationalError as exc:
        if _missing_schema(exc):
            return None
        raise
    if row is None or type(row[0]) is not str or len(row[0].encode("utf-8")) > _MAX_SUMMARY_BYTES:
        return None
    if not verify_summary(campaign, row[2], row[0], row[1]):
        return None
    return json.loads(row[0])


def _public_summary(campaign_slug, facts, model):
    if facts is None or model is None:
        return {"exists": False, "health": "missing", "campaign": None}
    if facts.slug != campaign_slug or model.slug != campaign_slug or facts.system != model.system:
        raise ValueError("Campaign summary source identities disagree.")
    fields = {name: getattr(model, name) for name in ("slug", "title", "summary", "system")}
    if any(type(value) is not str for value in fields.values()):
        raise ValueError("Campaign summary requires plain string fields.")
    if type(model.current_session) is not int or model.current_session < 0:
        raise ValueError("Campaign summary requires a nonnegative session.")
    fields["current_session"] = model.current_session
    return {"exists": True, "health": "ready", "campaign": fields}


def prepare_summary(app, campaign) -> bool:
    """Prove ordinary campaign health, then publish with a fresh-epoch CAS.

    This worker-only entry point owns its application context and read snapshot.
    It never invents an actor, writes an audit row or caches viewer permissions.
    Integrity failures publish nothing; the prior token cannot satisfy a stale
    read. Truly absent, blocked or tombstoned config has no publishable token.
    """
    # Keep migration SQL imports independent of db.py's migrations import.
    from .db import get_db

    if has_request_context():
        raise RuntimeError("Campaign summary preparation belongs to the worker.")
    with app.app_context():
        if not producer_identity_available():
            return False
        db = get_db()
        if db.in_transaction:
            raise RuntimeError("Campaign summary preparation requires its own snapshot.")
        if read_summary(db, campaign) is not None:
            return True
        token = None
        try:
            db.execute("BEGIN")
            try:
                token = campaign_token(db, campaign)
                if token is None:
                    return False
                changes = db.total_changes
                repository = app.extensions["repository_store"]
                facts = repository.get_campaign_access_facts(campaign)
                # Missing facts already produce the normal campaign 404. Avoid
                # allowing an unrelated campaign's repository load to change it.
                model = repository.get().get_campaign(campaign) if facts is not None else None
                summary = _public_summary(campaign, facts, model)
                if summary["exists"]:
                    from .character_repository import CharacterRepository
                    from .character_presenter import present_character_definition_directory
                    character_repository = app.extensions.get("character_repository")
                    if type(character_repository) is not CharacterRepository:
                        raise ValueError("Character directory requires the native repository.")
                    definitions = CharacterRepository.list_committed_character_directory(
                        character_repository, campaign)
                    summary["directory_schema"] = 1
                    summary["character_directory"] = present_character_definition_directory(definitions)
                if db.total_changes != changes:
                    raise RuntimeError("Campaign summary computation performed a database write.")
                encoded = json.dumps(summary, ensure_ascii=False, allow_nan=False,
                    sort_keys=True, separators=(",", ":"))
                if len(encoded.encode("utf-8")) > _MAX_SUMMARY_BYTES:
                    raise ValueError("Campaign summary exceeds its storage budget.")
            finally:
                db.rollback()
        except (ValueError, sqlite3.Error, OSError):
            return False
        # Computation's read snapshot has closed. No stale read transaction is
        # upgraded, and publication cannot invalidate its own source token.
        with owned_write(db):
            if campaign_token(db, campaign) != token:
                return False
            db.execute("""INSERT INTO main.prepared_campaign_summaries
                (campaign_slug,input_token,summary_json,signature,published_at)
                VALUES(?,?,?,?,unixepoch('now')) ON CONFLICT(campaign_slug) DO UPDATE SET
                  input_token=excluded.input_token,summary_json=excluded.summary_json,
                  signature=excluded.signature,published_at=excluded.published_at""",
                (campaign, token, encoded, summary_signature(campaign, token, encoded)))
            return True
