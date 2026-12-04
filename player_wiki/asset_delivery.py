"""Select and deliver local campaign assets."""

from __future__ import annotations

from base64 import b64encode
from datetime import datetime, timezone
from io import BytesIO
import os
from pathlib import Path
import stat
from typing import Any, BinaryIO
from zlib import adler32

from flask import Response, current_app, g, request, send_file
from werkzeug.wsgi import ClosingIterator

from .auth_store import isoformat
from .input_limits import MAX_INGRESS_FILE_BYTES
from .raster_media import validated_raster_media_type


def resolve_campaign_asset_file(
    campaign: Any, asset_path: str, *, _assets_root: Path | None = None,
) -> Path | None:
    """Resolve an existing campaign asset without allowing traversal outside its root."""

    normalized_asset_path = asset_path.strip().replace("\\", "/")
    if not normalized_asset_path:
        return None

    assets_root = Path(campaign.assets_dir).resolve() if _assets_root is None else _assets_root
    candidate = (assets_root / normalized_asset_path).resolve()
    if assets_root not in candidate.parents and candidate != assets_root:
        return None
    if not candidate.is_file():
        return None
    return candidate


def _asset_identity(details: os.stat_result) -> tuple[int, int, int, int]:
    return details.st_dev, details.st_ino, details.st_size, details.st_mtime_ns


def _regular_file(details: os.stat_result) -> bool:
    return stat.S_ISREG(details.st_mode) and not (
        getattr(details, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def verify_selected_asset(path: Path, stream: BinaryIO, selected: os.stat_result) -> None:
    named = path.lstat()
    actual = os.fstat(stream.fileno())
    if (not _regular_file(selected)
            or not _regular_file(named)
            or _asset_identity(selected) != _asset_identity(actual)
            or _asset_identity(selected) != _asset_identity(named)
            or path.resolve(strict=True) != path.absolute()):
        raise FileNotFoundError("The selected asset changed.")


def open_selected_asset(path: Path) -> tuple[BinaryIO, os.stat_result]:
    """Return one owned file handle and corroborate its authorized name."""
    selected = path.lstat()
    if not _regular_file(selected):
        raise FileNotFoundError("The selected asset is unavailable.")
    flags = (os.O_RDONLY | getattr(os, "O_BINARY", 0)
             | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    descriptor = os.open(path, flags)
    try:
        stream = os.fdopen(descriptor, "rb")
    except BaseException:
        try:
            os.close(descriptor)
        except OSError:
            pass
        raise
    try:
        verify_selected_asset(path, stream, selected)
    except BaseException:
        stream.close()
        raise
    return stream, selected


def send_legacy_campaign_asset(path: Path, *, cache_filename: str | None = None) -> Response:
    """Send a bounded inline snapshot or the originally opened attachment."""
    stream, selected = open_selected_asset(path)
    body = stream
    try:
        media_type = None
        size = selected.st_size
        if size <= MAX_INGRESS_FILE_BYTES:
            data = stream.read(MAX_INGRESS_FILE_BYTES + 1)
            verify_selected_asset(path, stream, selected)
            if len(data) != size:
                raise FileNotFoundError("The selected asset changed.")
            stream.close()
            body = BytesIO(data)
            media_type = validated_raster_media_type(path.suffix, data)
        if media_type is None:
            g.restrict_campaign_asset_csp = True

        # Preserve the existing path-based conditional response identity.
        filename = str(path) if cache_filename is None else cache_filename
        check = adler32(filename.encode()) & 0xFFFFFFFF
        response = send_file(
            body, mimetype=media_type or "application/octet-stream",
            as_attachment=media_type is None, download_name=path.name,
            etag=f"{selected.st_mtime}-{size}-{check}", last_modified=selected.st_mtime,
            conditional=False, max_age=lambda _: current_app.get_send_file_max_age(filename),
        )
        response.content_length = size
        return response.make_conditional(request.environ, accept_ranges=True, complete_length=size)
    except BaseException:
        body.close()
        raise


def stream_asset_file_record(path: Path, summary: dict[str, Any]) -> Response:
    """Stream the full existing manager JSON representation in bounded chunks."""
    stream, selected = open_selected_asset(path)
    try:
        size = selected.st_size
        timestamp = isoformat(datetime.fromtimestamp(selected.st_mtime, timezone.utc))
        if size != summary["size_bytes"] or timestamp != summary["updated_at"]:
            raise FileNotFoundError("The selected asset changed.")
        fields = current_app.json.dumps(summary, separators=(",", ":")).encode("utf-8")
        prefix = b'{"ok":true,"asset_file":' + fields[:-1] + b',"data_base64":"'
        suffix = b'"}}\n'

        def body():
            yield prefix
            remaining = size
            while remaining:
                # This chunk size is divisible by three, so only the last chunk pads.
                count = min(remaining, 48 * 1024)
                data = stream.read(count)
                if len(data) != count:
                    raise OSError("The selected asset changed during delivery.")
                remaining -= count
                yield b64encode(data)
            if _asset_identity(os.fstat(stream.fileno())) != _asset_identity(selected):
                raise OSError("The selected asset changed during delivery.")
            yield suffix

        response = current_app.response_class(
            ClosingIterator(body(), stream.close), mimetype=current_app.json.mimetype,
            direct_passthrough=True,
        )
        response.content_length = len(prefix) + 4 * ((size + 2) // 3) + len(suffix)
        return response
    except BaseException:
        stream.close()
        raise

