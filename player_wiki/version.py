from __future__ import annotations

import os
import platform
import re
import subprocess
from pathlib import Path
from typing import Any, Mapping


DEFAULT_APP_VERSION = "0.0.0"


def read_app_version(base_dir: Path) -> str:
    override = os.getenv("PLAYER_WIKI_VERSION", "").strip()
    if override:
        return override

    version_path = base_dir / "VERSION"
    if not version_path.exists():
        return DEFAULT_APP_VERSION

    value = version_path.read_text(encoding="utf-8").strip()
    return value or DEFAULT_APP_VERSION


def _run_git_command(base_dir: Path, *arguments: str) -> str | None:
    try:
        completed = subprocess.run(
            ["git", "-C", str(base_dir), *arguments],
            check=True,
            capture_output=True,
            text=True,
        )
    except (FileNotFoundError, subprocess.CalledProcessError):
        return None

    value = completed.stdout.strip()
    return value or None


def is_canonical_git_sha(value: Any) -> bool:
    """Full lowercase Git object identity, including SHA-256 repositories."""
    return (type(value) is str and len(value) in (40, 64)
            and re.fullmatch(r"[0-9a-f]+", value) is not None
            and value != "0" * len(value))


def resolve_git_sha(base_dir: Path) -> str:
    override = os.getenv("PLAYER_WIKI_GIT_SHA", "").strip().lower()
    if override:
        # Full build metadata is a trusted assertion even in images without
        # .git. Abbreviations need actual unique local object/commit evidence;
        # neither revision expressions nor matching HEAD prefixes suffice.
        if re.fullmatch(r"[0-9a-f]{4,64}", override) is None:
            return "unknown"
        object_format = _run_git_command(base_dir, "rev-parse", "--show-object-format")
        full_length = {"sha1": 40, "sha256": 64}.get(object_format)
        if full_length is None:
            return override if is_canonical_git_sha(override) else "unknown"
        if len(override) == full_length:
            return override if is_canonical_git_sha(override) else "unknown"
        if len(override) > full_length:
            return "unknown"
        matches = _run_git_command(base_dir, "rev-parse", "--disambiguate=" + override)
        if not is_canonical_git_sha(matches):
            return "unknown"
        if _run_git_command(base_dir, "cat-file", "-t", matches) != "commit":
            return "unknown"
        return matches
    resolved = _run_git_command(base_dir, "rev-parse", "--verify", "HEAD^{commit}")
    return resolved if is_canonical_git_sha(resolved) else "unknown"


def resolve_git_dirty(base_dir: Path) -> bool:
    override = os.getenv("PLAYER_WIKI_GIT_DIRTY", "").strip().lower()
    if override in {"1", "true", "yes", "on"}:
        return True
    if override in {"0", "false", "no", "off"}:
        return False

    status_output = _run_git_command(base_dir, "status", "--short")
    if status_output is None:
        return False
    return bool(status_output)


def resolve_build_id(base_dir: Path, *, git_sha: str | None = None,
                     git_dirty: bool | None = None) -> str:
    override = os.getenv("PLAYER_WIKI_BUILD_ID", "").strip()
    if override:
        return override

    if git_sha is None:
        git_sha = resolve_git_sha(base_dir)
    if git_sha == "unknown":
        return "unknown"
    if git_dirty is None:
        git_dirty = resolve_git_dirty(base_dir)
    if git_dirty:
        return f"{git_sha}-dirty"
    return git_sha


def resolve_runtime() -> str:
    if os.getenv("FLY_APP_NAME", "").strip():
        return "fly"
    if os.getenv("PLAYER_WIKI_RUNTIME", "").strip():
        return os.getenv("PLAYER_WIKI_RUNTIME", "").strip()
    return "local"


def resolve_instance_name() -> str:
    explicit = os.getenv("PLAYER_WIKI_INSTANCE_NAME", "").strip()
    if explicit:
        return explicit

    fly_name = os.getenv("FLY_APP_NAME", "").strip()
    if fly_name:
        return fly_name

    return platform.node() or "unknown"


def build_public_app_metadata(config: Mapping[str, Any]) -> dict[str, str]:
    return {"version": str(config["APP_VERSION"]), "build_id": str(config["APP_BUILD_ID"])}


def build_app_metadata(config: Mapping[str, Any]) -> dict[str, Any]:
    return {
        **build_public_app_metadata(config),
        "git_sha": str(config["APP_GIT_SHA"]),
        "git_dirty": bool(config["APP_GIT_DIRTY"]),
        "runtime": str(config["APP_RUNTIME"]),
        "instance_name": str(config["APP_INSTANCE_NAME"]),
        "environment": str(config["APP_ENV"]),
        "base_url": str(config["BASE_URL"]),
    }
