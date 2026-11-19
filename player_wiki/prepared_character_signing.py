"""Authenticate worker-produced DTO bytes using the configured application key.

These MACs attest derived-byte production, never actor permission or current
source health. Source epochs and ordinary compiler proof remain independent.
"""
from __future__ import annotations

import hashlib
import hmac
import json

from flask import current_app

from .version import is_canonical_git_sha


def producer_identity_available(config=None) -> bool:
    """Unknown native diagnostic metadata cannot identify prepared producers."""
    if config is None:
        config = current_app.config
    return is_canonical_git_sha(config.get("APP_GIT_SHA"))


def _key():
    secret = current_app.config.get("SECRET_KEY")
    if isinstance(secret, str):
        secret = secret.encode("utf-8")
    if not isinstance(secret, bytes) or not secret:
        raise ValueError("Prepared DTO signing requires a configured application secret.")
    return hmac.new(secret, b"cpw/prepared-dto/signing-key/v1", hashlib.sha256).digest()


def recipe_identity(recipe) -> str | None:
    """Opaque public key identity; rotation makes existing input tokens stale."""
    if not producer_identity_available():
        return None
    key_id = hmac.new(_key(), b"cpw/prepared-dto/key-id/v1", hashlib.sha256).hexdigest()
    return json.dumps([recipe, key_id,
        str(current_app.config.get("APP_BUILD_ID", "unknown")),
        str(current_app.config.get("APP_GIT_SHA", "unknown")),
        bool(current_app.config.get("APP_GIT_DIRTY", False))], separators=(",", ":"))


def _mac(purpose, *fields):
    if not producer_identity_available():
        raise ValueError("Prepared DTO signing requires a canonical commit identity.")
    if any(type(field) is not str for field in fields):
        raise TypeError("Prepared signatures require exact string identities and payloads.")
    message = json.dumps([purpose, *fields], ensure_ascii=False,
        separators=(",", ":")).encode("utf-8")
    return hmac.new(_key(), message, hashlib.sha256).hexdigest()


def section_signature(campaign, character, version, token, section, payload):
    return _mac("cpw/prepared-dto/character-section/v1",
        campaign, character, version, token, section, payload)


def _verifiable(signature, fields):
    return (type(signature) is str and len(signature) == 64
        and all(character in "0123456789abcdef" for character in signature)
        and all(type(field) is str for field in fields))


def verify_section(campaign, character, version, token, section, payload, signature):
    if (not producer_identity_available()
            or not _verifiable(signature, (campaign, character, version, token, section, payload))):
        return False
    return hmac.compare_digest(signature,
        section_signature(campaign, character, version, token, section, payload))


def summary_signature(campaign, token, payload):
    return _mac("cpw/prepared-dto/campaign-summary/v1", campaign, token, payload)


def verify_summary(campaign, token, payload, signature):
    if not producer_identity_available() or not _verifiable(signature, (campaign, token, payload)):
        return False
    return hmac.compare_digest(signature, summary_signature(campaign, token, payload))
