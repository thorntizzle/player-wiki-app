from __future__ import annotations

import hashlib
from pathlib import Path

from flask import Flask, request, url_for


class StaticAssetVersions:
    def __init__(self, app: Flask) -> None:
        self._app = app
        self._versions: dict[str | tuple[int, int], tuple[tuple[int, ...], str]] = {}

    def resolve(self, filename: str) -> str | None:
        if not filename:
            return None

        static_root = self._app.static_folder
        if not static_root:
            return None

        static_file = Path(static_root) / filename
        try:
            stat = static_file.stat()
        except OSError:
            return None

        device = getattr(stat, "st_dev", None)
        inode = getattr(stat, "st_ino", None)
        change_time = getattr(stat, "st_ctime_ns", None)
        modified_time = getattr(stat, "st_mtime_ns", None)
        size = getattr(stat, "st_size", None)
        if (
            type(device) is int and device > 0
            and type(inode) is int and inode > 0
            and type(change_time) is int and change_time > 0
            and type(modified_time) is int
            and type(size) is int and size >= 0
        ):
            cache_key = (device, inode)
            signature = (modified_time, size, change_time)
        else:
            cache_key = str(static_file.resolve())
            signature = None

        cached = self._versions.get(cache_key)
        if cached is not None:
            if signature is None:
                signature = (int(stat.st_mtime_ns), stat.st_size)
            cached_signature, cached_version = cached
            if cached_signature == signature:
                return cached_version

        try:
            payload = static_file.read_bytes()
        except OSError:
            return None

        digest = hashlib.sha1(payload).hexdigest()[:16]
        if signature is None:
            signature = (int(stat.st_mtime_ns), stat.st_size)
        self._versions[cache_key] = (signature, digest)
        if len(self._versions) > 16:
            self._versions.clear()
        return digest

    def url(self, filename: str) -> str:
        version = self.resolve(filename)
        if version:
            return url_for("static", filename=filename, v=version)
        return url_for("static", filename=filename)

    def stylesheet_url(self, filename: str = "styles.css") -> str:
        return self.url(filename)

    def is_versioned_request(self) -> bool:
        if request.endpoint != "static":
            return False
        filename = str((request.view_args or {}).get("filename") or "")
        if not filename or Path(filename).suffix.lower() not in {".css", ".js"}:
            return False
        supplied_versions = request.args.getlist("v")
        if len(supplied_versions) != 1 or not supplied_versions[0]:
            return False
        current_version = self.resolve(filename)
        return current_version is not None and supplied_versions[0] == current_version
