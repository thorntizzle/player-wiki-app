from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from io import BytesIO
import mimetypes
from pathlib import Path, PurePosixPath
from struct import error as StructError
from typing import Any
import warnings

import yaml
from flask import current_app, has_app_context
from PIL import Image, ImageSequence, UnidentifiedImageError

from .auth_store import AuthStore, isoformat, utcnow
from .campaign_page_store import CampaignPageRecord, CampaignPageStore
from .character_models import CharacterDefinition, CharacterImportMetadata
from .character_path_safety import CharacterPathSafetyError, resolve_character_path, validate_character_slug
from .character_repository import load_campaign_character_config
from .character_service import build_initial_state, merge_state_with_definition
from .character_store import CharacterStateConflictError, CharacterStateStore
from .db import get_db
from .file_publication import atomic_write_bytes, atomic_write_text
from .input_limits import (
    MAX_INGRESS_FILE_BYTES,
    validate_json_markdown_fields,
    validate_markdown_value,
)
from .models import Campaign, Page, is_deprecated_wiki_identity, page_sort_key
from .repository import slugify
from .rich_text import sanitize_rich_markdown, sanitize_selected_markdown_fields
from .system_policy import default_systems_library_slug, is_dnd_5e_system, is_xianxia_system, normalize_system_code


class CampaignContentError(ValueError):
    pass


CAMPAIGN_CONFIG_EDITABLE_KEYS = {
    "title",
    "summary",
    "system",
    "current_session",
    "source_wiki_root",
    "systems_library",
    "allow_artificer_infusion_deactivation",
}

CHARACTER_RICH_MARKDOWN_FIELDS = frozenset(
    {
        "additional_notes_markdown",
        "allies_and_organizations_markdown",
        "background_markdown",
        "biography_markdown",
        "body_markdown",
        "description_markdown",
        "personality_markdown",
        "physical_description_markdown",
        "player_notes_markdown",
    }
)


@dataclass(slots=True)
class CampaignConfigRecord:
    campaign_slug: str
    config_path: Path
    config: dict[str, Any]
    updated_at: str


@dataclass(slots=True)
class CampaignPageFileRecord:
    page_ref: str
    relative_path: str
    file_path: Path
    metadata: dict[str, Any]
    body_markdown: str
    page: Page
    updated_at: str


@dataclass(frozen=True, slots=True)
class PreparedCampaignPageWrite:
    campaign_slug: str
    page_ref: str
    relative_path: str
    file_path: Path
    route_slug: str
    metadata: dict[str, Any]
    body_markdown: str = field(repr=False, compare=False)
    rendered_markdown: bytes = field(repr=False, compare=False)
    committed_revision: int | None = None
    committed_config_revision: int | None = None
    expected_updated_at: str | None = None


@dataclass(slots=True)
class CampaignAssetFileRecord:
    asset_ref: str
    relative_path: str
    file_path: Path
    size_bytes: int
    media_type: str
    updated_at: str


@dataclass(slots=True)
class CampaignCharacterFileRecord:
    character_slug: str
    character_dir: Path
    definition: CharacterDefinition
    import_metadata: CharacterImportMetadata
    updated_at: str
    state_created: bool = False


@dataclass(slots=True)
class DeletedCharacterContent:
    character_slug: str
    deleted_files: bool
    deleted_state: bool
    deleted_assignment: bool
    deleted_assets: bool


CAMPAIGN_ASSET_MEDIA_TYPE_BY_EXTENSION = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
}

CAMPAIGN_ASSET_FORMAT_BY_EXTENSION = {
    ".png": "PNG",
    ".jpg": "JPEG",
    ".jpeg": "JPEG",
    ".gif": "GIF",
    ".webp": "WEBP",
}

MAX_CAMPAIGN_ASSET_FRAME_PIXELS = 16_000_000
MAX_CAMPAIGN_ASSET_TOTAL_PIXELS = 64_000_000
MAX_CAMPAIGN_ASSET_FRAMES = 256
MAX_GIF_EXTENSION_BYTES = 65_536


def _timestamp_from_path(path: Path) -> str:
    return isoformat(datetime.fromtimestamp(path.stat().st_mtime, timezone.utc))


def _normalize_relative_file_ref(value: str, *, required_suffix: str) -> PurePosixPath:
    normalized = value.strip().replace("\\", "/").strip("/")
    if not normalized:
        raise CampaignContentError("A relative file reference is required.")

    pure_path = PurePosixPath(normalized)
    if pure_path.is_absolute() or ".." in pure_path.parts:
        raise CampaignContentError("Relative file references must stay within the campaign directory.")

    if required_suffix:
        if pure_path.suffix and pure_path.suffix.lower() != required_suffix.lower():
            raise CampaignContentError(f"Only {required_suffix} files are supported.")
        if not pure_path.suffix:
            pure_path = pure_path.with_suffix(required_suffix)

    return pure_path


def _resolve_relative_path(root_dir: Path, relative_ref: str, *, required_suffix: str = "") -> tuple[Path, PurePosixPath]:
    pure_path = _normalize_relative_file_ref(relative_ref, required_suffix=required_suffix)
    root_dir = root_dir.resolve()
    resolved_path = (root_dir / Path(*pure_path.parts)).resolve()
    if resolved_path != root_dir and root_dir not in resolved_path.parents:
        raise CampaignContentError("Resolved file path escapes the campaign directory.")
    return resolved_path, pure_path


def _dump_yaml(payload: dict[str, Any]) -> str:
    return yaml.safe_dump(
        payload,
        sort_keys=False,
        allow_unicode=True,
        default_flow_style=False,
    ).strip()


def _render_markdown_with_frontmatter(metadata: dict[str, Any], body_markdown: str) -> str:
    return f"---\n{_dump_yaml(metadata)}\n---\n\n{body_markdown.strip()}\n"


def _load_campaign_config_record(config_path: Path) -> CampaignConfigRecord:
    payload = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
    campaign_slug = str(payload.get("slug") or config_path.parent.name).strip() or config_path.parent.name
    return CampaignConfigRecord(
        campaign_slug=campaign_slug,
        config_path=config_path,
        config=dict(payload),
        updated_at=_timestamp_from_path(config_path),
    )


def _normalize_campaign_config_updates(updates: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(updates, dict):
        raise CampaignContentError("Campaign config updates must be an object.")

    unsupported_keys = sorted(key for key in updates if key not in CAMPAIGN_CONFIG_EDITABLE_KEYS)
    if unsupported_keys:
        raise CampaignContentError(
            "Unsupported campaign config fields: " + ", ".join(unsupported_keys)
        )

    normalized: dict[str, Any] = {}
    for key, value in updates.items():
        if key == "allow_artificer_infusion_deactivation":
            if type(value) is not bool:
                raise CampaignContentError(f"{key} must be a boolean.")
            normalized[key] = value
            continue
        if key == "current_session":
            try:
                normalized_value = int(value)
            except (TypeError, ValueError) as exc:
                raise CampaignContentError("current_session must be an integer.") from exc
            if normalized_value < 0:
                raise CampaignContentError("current_session must be zero or greater.")
            normalized[key] = normalized_value
            continue

        normalized_value = str(value or "").strip()
        if key == "title" and not normalized_value:
            raise CampaignContentError("Campaign title is required.")
        if key == "system":
            normalized_value = normalize_system_code(normalized_value)
        elif key == "systems_library":
            normalized_value = default_systems_library_slug(normalized_value)
        normalized[key] = normalized_value

    return normalized


def get_campaign_config_file(campaigns_dir: Path, campaign_slug: str) -> CampaignConfigRecord:
    config_path = campaigns_dir / campaign_slug / "campaign.yaml"
    from .committed_publication import active, config
    if active():
        row, value = config(campaign_slug)
        return CampaignConfigRecord(campaign_slug, config_path, value, row["committed_at"])
    if not config_path.exists():
        raise FileNotFoundError(f"Campaign config not found: {config_path}")
    return _load_campaign_config_record(config_path)


def update_campaign_config_file(
    campaigns_dir: Path,
    campaign_slug: str,
    *,
    updates: dict[str, Any],
) -> CampaignConfigRecord:
    from .committed_publication import active, publish_config
    if active():
        return publish_config(campaigns_dir, campaign_slug, updates)
    record = get_campaign_config_file(campaigns_dir, campaign_slug)
    normalized_updates = _normalize_campaign_config_updates(updates)
    updated_config = dict(record.config)
    updated_config.update(normalized_updates)
    record.config_path.write_text(_dump_yaml(updated_config) + "\n", encoding="utf-8")
    return _load_campaign_config_record(record.config_path)


def build_campaign_page_file_record(
    campaign: Campaign,
    page_record: CampaignPageRecord,
) -> CampaignPageFileRecord:
    content_dir = Path(campaign.player_content_dir)
    file_path = content_dir / Path(*PurePosixPath(page_record.relative_path).parts)
    return CampaignPageFileRecord(
        page_ref=page_record.page_ref,
        relative_path=page_record.relative_path,
        file_path=file_path,
        metadata=dict(page_record.metadata),
        body_markdown=page_record.body_markdown,
        page=page_record.page,
        updated_at=page_record.updated_at,
    )


def list_campaign_page_files(
    campaign: Campaign,
    *,
    page_store: CampaignPageStore,
) -> list[CampaignPageFileRecord]:
    content_dir = Path(campaign.player_content_dir)
    records = page_store.list_page_records(
        campaign.slug,
        content_dir=content_dir,
        include_body=False,
    )
    return sorted(
        [build_campaign_page_file_record(campaign, record) for record in records],
        key=lambda item: (*page_sort_key(item.page), item.relative_path),
    )


def get_campaign_page_file(
    campaign: Campaign,
    page_ref: str,
    *,
    page_store: CampaignPageStore,
) -> CampaignPageFileRecord | None:
    content_dir = Path(campaign.player_content_dir)
    _, pure_relative_path = _resolve_relative_path(content_dir, page_ref, required_suffix=".md")
    record = page_store.get_page_record(
        campaign.slug,
        pure_relative_path.with_suffix("").as_posix(),
        content_dir=content_dir,
        include_body=True,
    )
    if record is None:
        return None
    return build_campaign_page_file_record(campaign, record)


def prepare_campaign_page_write(
    campaign: Campaign,
    page_ref: str,
    *,
    metadata: dict[str, Any],
    body_markdown: str,
    page_store: CampaignPageStore,
    expected_updated_at: str | None = None,
) -> PreparedCampaignPageWrite:
    """Normalize and validate one page mutation without publishing it."""

    if not isinstance(metadata, dict):
        raise CampaignContentError("Page metadata must be an object.")
    if not isinstance(body_markdown, str):
        raise CampaignContentError("body_markdown must be a string.")
    try:
        validate_markdown_value(body_markdown)
    except ValueError as exc:
        raise CampaignContentError(str(exc)) from exc

    normalized_body_markdown = sanitize_rich_markdown(body_markdown)
    content_dir = Path(campaign.player_content_dir)
    file_path, pure_relative_path = _resolve_relative_path(
        content_dir,
        page_ref,
        required_suffix=".md",
    )
    normalized_metadata = dict(metadata)
    normalized_page_ref = pure_relative_path.with_suffix("").as_posix()
    normalized_metadata.setdefault("slug", normalized_page_ref)
    default_section = (
        PurePosixPath(normalized_page_ref).parts[0].replace("-", " ").title()
        if PurePosixPath(normalized_page_ref).parts
        else "Pages"
    )
    normalized_section = str(normalized_metadata.get("section") or default_section).strip()
    normalized_page_type = str(normalized_metadata.get("type") or "page").strip()
    if (
        normalized_page_ref == "index"
        or normalized_page_ref.startswith("overview/")
        or is_deprecated_wiki_identity(normalized_section, normalized_page_type)
    ):
        raise CampaignContentError("Overview wiki pages are deprecated. Choose a supported section.")

    if normalized_section.casefold() == "mechanics":
        from .prepared_counter_capability import validate_optional_counter_capability
        try:
            validate_optional_counter_capability(normalized_metadata)
        except (ValueError, TypeError) as exc:
            raise CampaignContentError(str(exc)) from exc

    page_payload = page_store.validate_page_upsert(
        campaign.slug,
        normalized_page_ref,
        metadata=normalized_metadata,
        body_markdown=normalized_body_markdown,
    )
    rendered_markdown = _render_markdown_with_frontmatter(
        normalized_metadata,
        normalized_body_markdown,
    ).encode("utf-8")
    from .committed_publication import active, revision
    committed_revision = revision(campaign.slug, "page", normalized_page_ref) if active() else None
    config_revision = revision(campaign.slug, "config") if active() else None
    return PreparedCampaignPageWrite(
        campaign_slug=campaign.slug,
        page_ref=normalized_page_ref,
        relative_path=pure_relative_path.as_posix(),
        file_path=file_path,
        route_slug=str(page_payload["route_slug"]),
        metadata=normalized_metadata,
        body_markdown=normalized_body_markdown,
        rendered_markdown=rendered_markdown,
        committed_revision=committed_revision,
        committed_config_revision=config_revision,
        expected_updated_at=expected_updated_at,
    )


def write_campaign_page_file(
    campaign: Campaign,
    page_ref: str,
    *,
    metadata: dict[str, Any],
    body_markdown: str,
    page_store: CampaignPageStore,
) -> CampaignPageFileRecord:
    from .committed_publication import active
    if active():
        raise CampaignContentError("Use committed page reconciliation for this publication.")
    prepared = prepare_campaign_page_write(
        campaign,
        page_ref,
        metadata=metadata,
        body_markdown=body_markdown,
        page_store=page_store,
    )
    connection = get_db()
    content_dir = Path(campaign.player_content_dir)
    previous_contents = (
        prepared.file_path.read_text(encoding="utf-8")
        if prepared.file_path.exists()
        else None
    )

    try:
        page_store.upsert_page(
            campaign.slug,
            prepared.page_ref,
            metadata=prepared.metadata,
            body_markdown=prepared.body_markdown,
            commit=False,
        )
        prepared.file_path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_bytes(prepared.file_path, prepared.rendered_markdown)
        connection.commit()
    except Exception:
        connection.rollback()
        try:
            if previous_contents is None:
                if prepared.file_path.exists():
                    prepared.file_path.unlink()
                    _prune_empty_parent_dirs(prepared.file_path.parent, stop_dir=content_dir)
            else:
                prepared.file_path.parent.mkdir(parents=True, exist_ok=True)
                atomic_write_text(prepared.file_path, previous_contents, encoding="utf-8")
        except OSError:
            pass
        raise

    record = page_store.get_page_record(
        campaign.slug,
        prepared.page_ref,
        include_body=True,
    )
    if record is None:
        raise RuntimeError("Campaign page was not readable after writing.")
    return build_campaign_page_file_record(campaign, record)


def delete_campaign_page_file(
    campaign: Campaign,
    page_ref: str,
    *,
    page_store: CampaignPageStore,
) -> CampaignPageFileRecord | None:
    from .committed_publication import active
    if active():
        raise CampaignContentError("Use committed page reconciliation for this deletion.")
    existing = get_campaign_page_file(campaign, page_ref, page_store=page_store)
    if existing is None:
        return None

    connection = get_db()
    previous_contents = (
        existing.file_path.read_text(encoding="utf-8")
        if existing.file_path.exists()
        else None
    )
    try:
        page_store.delete_page(campaign.slug, existing.page_ref, commit=False)
        if existing.file_path.exists():
            existing.file_path.unlink()
            _prune_empty_parent_dirs(existing.file_path.parent, stop_dir=Path(campaign.player_content_dir))
        connection.commit()
    except Exception:
        connection.rollback()
        try:
            if previous_contents is not None and not existing.file_path.exists():
                existing.file_path.parent.mkdir(parents=True, exist_ok=True)
                atomic_write_text(existing.file_path, previous_contents, encoding="utf-8")
        except OSError:
            pass
        raise

    return existing


def guess_campaign_asset_media_type(file_path: Path) -> str:
    media_type, _ = mimetypes.guess_type(file_path.name)
    if media_type is None:
        media_type = CAMPAIGN_ASSET_MEDIA_TYPE_BY_EXTENSION.get(file_path.suffix.lower())
    return media_type or "application/octet-stream"


def _gif_within_decode_limits(data_blob: bytes) -> bool:
    """Bound GIF canvas growth and frame traversal before Pillow seeks frames."""
    data = memoryview(data_blob)
    size = len(data)
    if size < 13 or bytes(data[:6]) not in {b"GIF87a", b"GIF89a"}:
        return False

    canvas_width = int.from_bytes(data[6:8], "little")
    canvas_height = int.from_bytes(data[8:10], "little")
    if not canvas_width or not canvas_height or canvas_width * canvas_height > MAX_CAMPAIGN_ASSET_FRAME_PIXELS:
        return False

    offset = 13
    if data[10] & 0x80:
        palette_bytes = 3 << ((data[10] & 0x07) + 1)
        if palette_bytes > size - offset:
            return False
        offset += palette_bytes

    def skip_sub_blocks(position: int, *, max_end: int | None = None) -> int | None:
        while position < size:
            if max_end is not None and position >= max_end:
                return None
            block_size = data[position]
            position += 1
            if block_size == 0:
                return position
            if block_size > size - position or (max_end is not None and block_size > max_end - position):
                return None
            position += block_size
        return None

    frame_count = 0
    total_pixels = 0
    extension_bytes = 0
    while offset < size:
        marker = data[offset]
        offset += 1
        if marker == 0x3B:  # trailer
            return frame_count > 0
        if marker == 0x21:  # extension and its data sub-blocks
            if offset >= size:
                return False
            extension_start = offset - 1
            offset = skip_sub_blocks(
                offset + 1,
                max_end=extension_start + MAX_GIF_EXTENSION_BYTES - extension_bytes,
            )
            if offset is None:
                return False
            extension_bytes += offset - extension_start
            continue
        if marker != 0x2C or size - offset < 9:  # image descriptor
            return False

        left = int.from_bytes(data[offset : offset + 2], "little")
        top = int.from_bytes(data[offset + 2 : offset + 4], "little")
        width = int.from_bytes(data[offset + 4 : offset + 6], "little")
        height = int.from_bytes(data[offset + 6 : offset + 8], "little")
        descriptor_flags = data[offset + 8]
        offset += 9
        frame_count += 1
        if not width or not height or frame_count > MAX_CAMPAIGN_ASSET_FRAMES:
            return False

        canvas_width = max(canvas_width, left + width)
        canvas_height = max(canvas_height, top + height)
        canvas_pixels = canvas_width * canvas_height
        disposal_pixels = width * height
        total_pixels += canvas_pixels
        if (
            canvas_pixels > MAX_CAMPAIGN_ASSET_FRAME_PIXELS
            or disposal_pixels > MAX_CAMPAIGN_ASSET_FRAME_PIXELS
            or total_pixels > MAX_CAMPAIGN_ASSET_TOTAL_PIXELS
        ):
            return False

        if descriptor_flags & 0x80:
            palette_bytes = 3 << ((descriptor_flags & 0x07) + 1)
            if palette_bytes > size - offset:
                return False
            offset += palette_bytes
        if offset >= size:  # LZW minimum code size
            return False
        offset = skip_sub_blocks(offset + 1)
        if offset is None:
            return False
    return False


def validated_campaign_asset_media_type(file_path: Path, *, data_blob: bytes | None = None) -> str | None:
    """Return an inline MIME only for matching raster bytes within decode limits."""
    extension = file_path.suffix.lower()
    expected_format = CAMPAIGN_ASSET_FORMAT_BY_EXTENSION.get(extension)
    if expected_format is None:
        return None
    if data_blob is not None and (not data_blob or len(data_blob) > MAX_INGRESS_FILE_BYTES):
        return None

    if data_blob is None:
        with file_path.open("rb") as asset_stream:
            data_blob = asset_stream.read(MAX_INGRESS_FILE_BYTES + 1)
        if not data_blob or len(data_blob) > MAX_INGRESS_FILE_BYTES:
            return None
    is_gif = data_blob.startswith((b"GIF87a", b"GIF89a"))
    if expected_format == "GIF":
        if not is_gif or not _gif_within_decode_limits(data_blob):
            return None
    elif is_gif:
        return None
    elif expected_format == "PNG" and not data_blob.startswith(b"\x89PNG\r\n\x1a\n"):
        return None
    elif expected_format == "JPEG" and not data_blob.startswith(b"\xff\xd8\xff"):
        return None
    elif expected_format == "WEBP" and not (data_blob.startswith(b"RIFF") and data_blob[8:12] == b"WEBP"):
        return None

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(data_blob)) as image:
                if image.format != expected_format:
                    return None
                total_pixels = 0
                for frame_number, frame in enumerate(ImageSequence.Iterator(image), start=1):
                    if frame_number > MAX_CAMPAIGN_ASSET_FRAMES:
                        return None
                    frame_pixels = frame.width * frame.height
                    total_pixels += frame_pixels
                    if (
                        frame_pixels > MAX_CAMPAIGN_ASSET_FRAME_PIXELS
                        or total_pixels > MAX_CAMPAIGN_ASSET_TOTAL_PIXELS
                    ):
                        return None
                    frame.load()
            with Image.open(BytesIO(data_blob)) as image:
                image.verify()
    except (OSError, SyntaxError, ValueError, EOFError, IndexError, StructError, UnidentifiedImageError, Image.DecompressionBombWarning, Image.DecompressionBombError):
        return None
    return CAMPAIGN_ASSET_MEDIA_TYPE_BY_EXTENSION[extension]


def _load_asset_file_record(assets_dir: Path, file_path: Path) -> CampaignAssetFileRecord:
    relative_path = file_path.relative_to(assets_dir).as_posix()
    return CampaignAssetFileRecord(
        asset_ref=relative_path,
        relative_path=relative_path,
        file_path=file_path,
        size_bytes=file_path.stat().st_size,
        media_type=guess_campaign_asset_media_type(file_path),
        updated_at=_timestamp_from_path(file_path),
    )


def list_campaign_asset_files(campaign: Campaign) -> list[CampaignAssetFileRecord]:
    assets_dir = Path(campaign.assets_dir)
    if not assets_dir.exists():
        return []

    return [
        _load_asset_file_record(assets_dir, file_path)
        for file_path in sorted(path for path in assets_dir.rglob("*") if path.is_file())
    ]


def get_campaign_asset_file_record(campaign: Campaign, asset_ref: str) -> CampaignAssetFileRecord | None:
    assets_dir = Path(campaign.assets_dir)
    file_path, _ = _resolve_relative_path(assets_dir, asset_ref)
    if not file_path.exists() or not file_path.is_file():
        return None
    return _load_asset_file_record(assets_dir, file_path)


def write_campaign_asset_file(
    campaign: Campaign,
    asset_ref: str,
    *,
    data_blob: bytes,
) -> CampaignAssetFileRecord:
    if not isinstance(data_blob, (bytes, bytearray)):
        raise CampaignContentError("Asset file data must be bytes.")
    if len(data_blob) > MAX_INGRESS_FILE_BYTES:
        raise CampaignContentError("Asset files must stay under 8 MB.")

    assets_dir = Path(campaign.assets_dir)
    file_path, _ = _resolve_relative_path(assets_dir, asset_ref)
    if file_path.exists() and file_path.is_dir():
        raise CampaignContentError("Asset file references must point to files, not directories.")
    if validated_campaign_asset_media_type(file_path, data_blob=bytes(data_blob)) is None:
        raise CampaignContentError("Asset files must be valid PNG, JPEG, GIF, or WebP images matching their extension.")

    file_path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_bytes(file_path, bytes(data_blob))
    return _load_asset_file_record(assets_dir, file_path)


def delete_campaign_asset_file(campaign: Campaign, asset_ref: str) -> CampaignAssetFileRecord | None:
    existing = get_campaign_asset_file_record(campaign, asset_ref)
    if existing is None:
        return None

    existing.file_path.unlink()
    _prune_empty_parent_dirs(existing.file_path.parent, stop_dir=Path(campaign.assets_dir))
    return existing


def _load_character_file_record(campaigns_dir: Path, campaign_slug: str, character_slug: str) -> CampaignCharacterFileRecord | None:
    from .character_reconciliation import is_character_reconciliation_protected
    from .committed_publication import active

    try:
        validate_character_slug(character_slug)
    except CharacterPathSafetyError:
        return None
    if active():
        from .committed_character_publication import exact_character, portrait_bytes
        from .db import get_db
        connection = get_db()
        owned = not connection.in_transaction
        if owned:
            connection.execute("BEGIN")
        try:
            source = exact_character(campaign_slug, character_slug, connection=connection)
            if source is None:
                return None
            portrait_bytes(campaign_slug, character_slug, connection=connection)
            config = load_campaign_character_config(campaigns_dir, campaign_slug)
            if not config.characters_dir.resolve().is_relative_to(config.campaign_dir.resolve()):
                raise CampaignContentError("Committed Character directory is unsafe.")
            return CampaignCharacterFileRecord(
                character_slug=character_slug,
                character_dir=resolve_character_path(config.characters_dir, character_slug),
                definition=CharacterDefinition.from_dict(yaml.safe_load(source["primary_bytes"].decode("utf-8"))),
                import_metadata=CharacterImportMetadata.from_dict(yaml.safe_load(source["secondary_bytes"].decode("utf-8"))),
                updated_at=source["committed_at"],
            )
        finally:
            if owned:
                connection.rollback()
    if is_character_reconciliation_protected(campaign_slug, character_slug):
        return None
    config = load_campaign_character_config(campaigns_dir, campaign_slug)
    try:
        character_dir = resolve_character_path(config.characters_dir, character_slug)
        definition_path = resolve_character_path(config.characters_dir, character_slug, "definition.yaml")
        import_path = resolve_character_path(config.characters_dir, character_slug, "import.yaml")
    except CharacterPathSafetyError:
        return None
    if not definition_path.exists() or not import_path.exists():
        return None

    definition_payload = yaml.safe_load(definition_path.read_text(encoding="utf-8")) or {}
    if (
        str(definition_payload.get("campaign_slug") or "") != campaign_slug
        or str(definition_payload.get("character_slug") or "") != character_slug
    ):
        return None
    import_payload = yaml.safe_load(import_path.read_text(encoding="utf-8")) or {}
    definition = CharacterDefinition.from_dict(definition_payload)
    import_metadata = CharacterImportMetadata.from_dict(import_payload)
    return CampaignCharacterFileRecord(
        character_slug=character_slug,
        character_dir=character_dir,
        definition=definition,
        import_metadata=import_metadata,
        updated_at=max(_timestamp_from_path(definition_path), _timestamp_from_path(import_path)),
    )


def list_campaign_character_files(campaigns_dir: Path, campaign_slug: str) -> list[CampaignCharacterFileRecord]:
    config = load_campaign_character_config(campaigns_dir, campaign_slug)
    if not config.characters_dir.exists():
        return []

    records: list[CampaignCharacterFileRecord] = []
    for definition_path in sorted(config.characters_dir.glob("*/definition.yaml")):
        record = _load_character_file_record(campaigns_dir, campaign_slug, definition_path.parent.name)
        if record is not None:
            records.append(record)
    return records


def get_campaign_character_file(
    campaigns_dir: Path,
    campaign_slug: str,
    character_slug: str,
) -> CampaignCharacterFileRecord | None:
    return _load_character_file_record(campaigns_dir, campaign_slug, character_slug)


def write_campaign_character_file(
    campaigns_dir: Path,
    campaign_slug: str,
    character_slug: str,
    *,
    definition_payload: dict[str, Any],
    import_metadata_payload: dict[str, Any] | None,
    state_store: CharacterStateStore,
    coordinator: Any | None = None,
) -> CampaignCharacterFileRecord:
    try:
        validate_character_slug(character_slug)
    except CharacterPathSafetyError as exc:
        raise CampaignContentError(str(exc)) from exc
    if not isinstance(definition_payload, dict):
        raise CampaignContentError("Character definition must be an object.")
    if import_metadata_payload is not None and not isinstance(import_metadata_payload, dict):
        raise CampaignContentError("import_metadata must be an object when provided.")
    try:
        validate_json_markdown_fields(definition_payload)
    except ValueError as exc:
        raise CampaignContentError(str(exc)) from exc

    config = load_campaign_character_config(campaigns_dir, campaign_slug)
    from .character_reconciliation import (
        CharacterPublicationConflict,
        is_character_reconciliation_protected,
    )

    if coordinator is not None:
        try:
            coordinator.recover_key(campaign_slug, character_slug)
        except (CharacterPublicationConflict, CharacterStateConflictError) as exc:
            raise CampaignContentError(str(exc)) from exc

    if is_character_reconciliation_protected(campaign_slug, character_slug):
        raise CampaignContentError(
            "This character has an active reconciliation operation and requires repair."
        )
    existing_record = get_campaign_character_file(campaigns_dir, campaign_slug, character_slug)
    from .character_equipment_activation import has_legacy_activation_fields
    if (existing_record is not None
            and is_dnd_5e_system(existing_record.definition.system)
            and has_legacy_activation_fields({**definition_payload, "system": existing_record.definition.system})):
        raise CampaignContentError(
            "Equipment activation must use the revisioned equipment action, not raw Character content PUT."
        )

    normalized_definition_payload = sanitize_selected_markdown_fields(
        definition_payload,
        CHARACTER_RICH_MARKDOWN_FIELDS,
    )
    normalized_definition_payload["campaign_slug"] = campaign_slug
    normalized_definition_payload["character_slug"] = character_slug
    normalized_definition_payload.setdefault("status", "active")
    normalized_definition_payload.setdefault("system", config.system)
    if not normalized_definition_payload.get("name"):
        normalized_definition_payload["name"] = slugify(character_slug).replace("-", " ").title()
    definition = CharacterDefinition.from_dict(normalized_definition_payload)

    default_import_payload = (
        existing_record.import_metadata.to_dict()
        if existing_record is not None
        else {
            "campaign_slug": campaign_slug,
            "character_slug": character_slug,
            "source_path": f"api://campaigns/{campaign_slug}/characters/{character_slug}",
            "imported_at_utc": isoformat(utcnow()),
            "parser_version": "api-v1",
            "import_status": "managed",
            "warnings": [],
        }
    )
    if import_metadata_payload:
        default_import_payload.update(import_metadata_payload)
    default_import_payload["campaign_slug"] = campaign_slug
    default_import_payload["character_slug"] = character_slug
    if not default_import_payload.get("imported_at_utc"):
        default_import_payload["imported_at_utc"] = isoformat(utcnow())
    if not default_import_payload.get("parser_version"):
        default_import_payload["parser_version"] = "api-v1"
    if not default_import_payload.get("import_status"):
        default_import_payload["import_status"] = "managed"
    import_metadata = CharacterImportMetadata.from_dict(default_import_payload)

    from .committed_publication import active
    if active():
        if coordinator is None:
            raise CampaignContentError("Activated Character publication coordinator is unavailable.")
        prior_record = coordinator.repository.get_character(campaign_slug, character_slug)
        if prior_record is None:
            from .db import get_db
            if get_db().execute(
                "SELECT 1 FROM committed_source_current WHERE campaign_slug=? "
                "AND object_kind='character' AND object_ref=?", (campaign_slug, character_slug)
            ).fetchone():
                raise CampaignContentError("Character committed proof needs manager repair.")
            published = coordinator.create(definition, import_metadata, build_initial_state(definition),
                                           operation_kind="content_api_create")
            created = True
        else:
            if is_dnd_5e_system(definition.system):
                from .character_equipment_activation import reconcile_equipment_state_for_raw_update
                desired_state = reconcile_equipment_state_for_raw_update(
                    definition, prior_record.state_record.state
                )
                authority_provider = getattr(coordinator, "numeric_authority_provider", None)
                source_authority = (
                    authority_provider(prior_record, definition)
                    if callable(authority_provider) else None
                )
                validated_state = state_store.prepare_initial_state(
                    definition, desired_state, source_authority=source_authority,
                    previous_state=prior_record.state_record.state,
                ).validated_state
                baseline_state = state_store.prepare_initial_state(
                    definition, prior_record.state_record.state,
                    source_authority=source_authority,
                    previous_state=prior_record.state_record.state,
                ).validated_state
                if (any(validated_state.get(key) != baseline_state.get(key)
                        for key in set(validated_state) | set(baseline_state)
                        if key not in {"inventory", "equipment_activation"})
                        or list(validated_state.get("inventory") or [])[:len(baseline_state.get("inventory") or [])]
                        != list(baseline_state.get("inventory") or [])):
                    raise CampaignContentError(
                        "Raw DND Character update would alter SQLite state beyond new equipment rows."
                    )
            else:
                desired_state = merge_state_with_definition(definition, prior_record.state_record.state)
            published = coordinator.update(
                prior_record, definition, import_metadata, desired_state,
                expected_revision=prior_record.state_record.revision,
                operation_kind="content_api_update",
            )
            created = False
        from .db import get_db
        generation = get_db().execute(
            "SELECT committed_at FROM committed_source_generations WHERE campaign_slug=? "
            "AND object_kind='character' AND object_ref=? AND revision=?",
            (campaign_slug, character_slug, published.committed_revision),
        ).fetchone()
        if generation is None:
            raise CampaignContentError("Committed Character acknowledgement is unavailable.")
        return CampaignCharacterFileRecord(
            character_slug=character_slug,
            character_dir=resolve_character_path(config.characters_dir, character_slug),
            definition=published.definition,
            import_metadata=published.import_metadata,
            updated_at=generation["committed_at"],
            state_created=created,
        )

    try:
        character_dir = resolve_character_path(config.characters_dir, character_slug)
        definition_path = resolve_character_path(config.characters_dir, character_slug, "definition.yaml")
        import_path = resolve_character_path(config.characters_dir, character_slug, "import.yaml")
    except CharacterPathSafetyError as exc:
        raise CampaignContentError(str(exc)) from exc
    definition_exists = definition_path.exists()
    import_exists = import_path.exists()
    existing_state = state_store.get_state(campaign_slug, character_slug)
    if (existing_record is not None and existing_state is None
            and is_dnd_5e_system(existing_record.definition.system)):
        raise CampaignContentError(
            "The DND Character source has no SQLite state and requires separate operator reconciliation."
        )
    if coordinator is not None and (
        definition_exists,
        import_exists,
        existing_state is not None,
    ) not in {
        (False, False, False),
        (True, True, True),
    }:
        raise CampaignContentError(
            "The character target is incomplete and requires repair before update."
        )
    if (
        coordinator is not None
        and not definition_exists
        and not import_exists
        and existing_state is None
    ):
        coordinator.create(
            definition,
            import_metadata,
            build_initial_state(definition),
            operation_kind="content_api_create",
        )
        record = _load_character_file_record(
            campaigns_dir,
            campaign_slug,
            character_slug,
        )
        if record is None:
            raise RuntimeError("Character files were not readable after reconciliation.")
        record.state_created = True
        return record
    if coordinator is not None and definition_exists and import_exists:
        prior_record = coordinator.repository.get_character(
            campaign_slug,
            character_slug,
        )
        if prior_record is None:
            raise CampaignContentError(
                "The character target is incomplete and requires repair before update."
            )
        if is_dnd_5e_system(definition.system):
            from .character_equipment_activation import reconcile_equipment_state_for_raw_update
            authority_provider = getattr(coordinator, "numeric_authority_provider", None)
            source_authority = authority_provider(prior_record, definition) if callable(authority_provider) else None
            desired_state = reconcile_equipment_state_for_raw_update(
                definition, prior_record.state_record.state
            )
            validated_state = state_store.prepare_initial_state(
                definition, desired_state,
                source_authority=source_authority,
                previous_state=prior_record.state_record.state,
            ).validated_state
            # Compare against the same validator pass the pre-cutover raw PUT
            # already performed on its byte-for-byte prior-state input.
            baseline_state = state_store.prepare_initial_state(
                definition, prior_record.state_record.state,
                source_authority=source_authority,
                previous_state=prior_record.state_record.state,
            ).validated_state
            if (any(validated_state.get(key) != baseline_state.get(key)
                    for key in set(validated_state) | set(baseline_state)
                    if key not in {"inventory", "equipment_activation"})
                    or list(validated_state.get("inventory") or [])[:len(baseline_state.get("inventory") or [])]
                    != list(baseline_state.get("inventory") or [])):
                raise CampaignContentError(
                    "Raw DND Character update would alter SQLite state beyond its prior validation behavior and new equipment rows."
                )
        else:
            desired_state = merge_state_with_definition(
                definition, prior_record.state_record.state,
            )
        try:
            coordinator.update(
                prior_record,
                definition,
                import_metadata,
                desired_state,
                expected_revision=prior_record.state_record.revision,
                updated_by_user_id=None,
                operation_kind="content_api_update",
            )
        except (CharacterPublicationConflict, CharacterStateConflictError) as exc:
            raise CampaignContentError(str(exc)) from exc
        record = _load_character_file_record(
            campaigns_dir,
            campaign_slug,
            character_slug,
        )
        if record is None:
            raise RuntimeError("Character files were not readable after reconciliation.")
        record.state_created = False
        return record
    character_dir.mkdir(parents=True, exist_ok=True)
    definition_path.write_text(_dump_yaml(definition.to_dict()) + "\n", encoding="utf-8")
    import_path.write_text(_dump_yaml(import_metadata.to_dict()) + "\n", encoding="utf-8")

    state_created = False
    existing_state = state_store.get_state(definition.campaign_slug, definition.character_slug)
    if existing_state is None:
        state_result = state_store.initialize_state_if_missing(definition, build_initial_state(definition))
        state_created = state_result.created
    elif is_xianxia_system(definition.system):
        merged_state = merge_state_with_definition(definition, existing_state.state)
        if merged_state != existing_state.state:
            state_store.replace_state(
                definition,
                merged_state,
                expected_revision=existing_state.revision,
            )
    record = _load_character_file_record(campaigns_dir, campaign_slug, character_slug)
    if record is None:
        raise RuntimeError("Character files were not readable after writing.")
    record.state_created = state_created
    return record


def delete_campaign_character_file(
    campaigns_dir: Path,
    campaign_slug: str,
    character_slug: str,
    *,
    state_store: CharacterStateStore,
    auth_store: AuthStore,
    coordinator: Any | None = None,
    operation_kind: str = "content_api",
    actor_user_id: int | None = None,
    audit_source: str | None = None,
    expected_definition_revision: int | None = None,
    expected_state_revision: int | None = None,
) -> DeletedCharacterContent | None:
    from .character_reconciliation import CharacterDeletionError

    try:
        validate_character_slug(character_slug)
    except CharacterPathSafetyError:
        return None
    if coordinator is None:
        if not has_app_context():
            raise CampaignContentError("Character deletion coordinator is unavailable.")
        coordinator = current_app.extensions.get("character_deletion_coordinator")
        if coordinator is None:
            raise CampaignContentError("Character deletion coordinator is unavailable.")
    try:
        deleted = coordinator.delete(
            campaign_slug,
            character_slug,
            operation_kind=operation_kind,
            actor_user_id=actor_user_id,
            audit_source=audit_source,
            expected_definition_revision=expected_definition_revision,
            expected_state_revision=expected_state_revision,
        )
    except CharacterDeletionError as exc:
        raise CampaignContentError(str(exc)) from exc
    if deleted is None:
        return None

    return DeletedCharacterContent(
        character_slug=character_slug,
        deleted_files=deleted.deleted_files,
        deleted_state=deleted.deleted_state,
        deleted_assignment=deleted.deleted_assignment,
        deleted_assets=deleted.deleted_assets,
    )


def _prune_empty_parent_dirs(path: Path, *, stop_dir: Path) -> None:
    current = path.resolve()
    stop_dir = stop_dir.resolve()
    while current != stop_dir and stop_dir in current.parents:
        if any(current.iterdir()):
            return
        current.rmdir()
        current = current.parent
