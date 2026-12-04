from __future__ import annotations

from io import BytesIO
from pathlib import Path

from .input_limits import IngressLimitError, MAX_INGRESS_FILE_BYTES
from .raster_media import CAMPAIGN_ASSET_MEDIA_TYPE_BY_EXTENSION, validated_raster_media_type

PUBLISHED_ARTICLE_WEBP_QUALITY = 82
PASSTHROUGH_ARTICLE_IMAGE_EXTENSIONS = {".gif", ".webp"}
ALLOWED_ARTICLE_IMAGE_EXTENSIONS = frozenset(CAMPAIGN_ASSET_MEDIA_TYPE_BY_EXTENSION)


def prepare_published_article_image(
    filename: str,
    data_blob: bytes | bytearray,
    *,
    quality: int = PUBLISHED_ARTICLE_WEBP_QUALITY,
    declared_length: int | None = None,
) -> tuple[str, bytes]:
    extension = Path(str(filename or "")).suffix.lower()
    if extension not in ALLOWED_ARTICLE_IMAGE_EXTENSIONS:
        raise ValueError("Wiki page images must be PNG, JPG, GIF, or WEBP files.")

    if len(data_blob) > MAX_INGRESS_FILE_BYTES or (
        declared_length is not None and declared_length > MAX_INGRESS_FILE_BYTES
    ):
        raise IngressLimitError("Wiki page images must stay under 8 MB.")
    if not data_blob:
        raise ValueError("Uploaded wiki page images cannot be empty.")
    if quality < 0 or quality > 100:
        raise ValueError("Image quality must be between 0 and 100.")

    try:
        from PIL import Image, UnidentifiedImageError
    except ModuleNotFoundError as exc:
        raise ValueError("Image conversion is unavailable; install pillow to enable image publishing.") from exc

    raw_bytes = bytes(data_blob)
    if validated_raster_media_type(extension, raw_bytes) is None:
        raise ValueError("Uploaded wiki page images must be valid image files.")
    if extension in PASSTHROUGH_ARTICLE_IMAGE_EXTENSIONS:
        return Path(str(filename or "image")).name, raw_bytes

    try:
        image = Image.open(BytesIO(raw_bytes))
    except UnidentifiedImageError as exc:
        raise ValueError("Uploaded wiki page images must be valid image files.") from exc

    try:
        with image:
            mode = image.mode
            if mode in {"RGBA", "RGB", "P", "LA", "L"}:
                source_image = image.convert("RGBA" if mode in {"RGBA", "LA"} else "RGB")
            else:
                source_image = image.convert("RGBA")

            output = BytesIO()
            source_image.save(output, format="WEBP", quality=quality)
            output_bytes = output.getvalue()
    except (OSError, SyntaxError) as exc:
        raise ValueError("Uploaded wiki page images must be valid image files.") from exc

    if len(output_bytes) > MAX_INGRESS_FILE_BYTES:
        raise ValueError("Wiki page images must stay under 8 MB.")
    converted_filename = Path(str(filename or "image")).with_suffix(".webp").name
    return converted_filename, output_bytes
