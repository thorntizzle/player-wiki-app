"""Own campaign custom-entry identity, persistence and ordinary save receipts."""
from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
from dataclasses import asdict, dataclass
import json
import re

from .campaign_visibility import VISIBILITY_PRIVATE, most_private_visibility
from .db import get_db
from .systems_models import CampaignEntryOverrideRecord, SystemsEntryRecord
from .systems_mutations import _editor_signature, _matches_editor_signature, systems_transaction


_IDENTITY_FIELDS = ("id", "library_slug", "source_id", "entry_key", "entry_type", "slug")


def campaign_custom_entry_key_owner(library_slug: str, entry_key: str) -> str | None:
    parts = entry_key.strip().split("|", 3) if isinstance(entry_key, str) else []
    if len(parts) == 4 and parts[:2] == [library_slug.lower(), "custom"]:
        return parts[2]
    return None


def is_custom_campaign_source(source):
    return source.license_class.strip().lower() == "custom_campaign"


def is_reserved_custom_source_id(source_id):
    return source_id.strip().upper().startswith("CUSTOM-")


def is_selectable_campaign_source(source, unambiguous_source_id):
    if is_custom_campaign_source(source):
        return source.source_id == unambiguous_source_id
    return not is_reserved_custom_source_id(source.source_id)


def unambiguous_campaign_custom_source_id(connection, campaign_slug, repository_slugs, source_id_for_slug):
    """Confirm whether a generated source ID can prove campaign ownership."""
    source_id = source_id_for_slug(campaign_slug)
    known_slugs = set(repository_slugs)
    known_slugs.update(row["campaign_slug"] for row in connection.execute(
        """
        SELECT campaign_slug FROM main.committed_source_current WHERE object_kind = 'config'
        UNION SELECT campaign_slug FROM main.campaign_system_policies
        UNION SELECT campaign_slug FROM main.campaign_enabled_sources WHERE source_id = ?
        """,
        (source_id,),
    ).fetchall())
    # Retained entries can outlive their campaign settings.
    for row in connection.execute(
        """
        SELECT entry.library_slug, entry.entry_key, owner.value AS owner_slug
        FROM main.systems_entries AS entry
        LEFT JOIN json_each(CASE WHEN json_valid(entry.metadata_json) THEN entry.metadata_json ELSE '{}' END) AS owner
            ON owner.key = 'custom_campaign_slug' AND owner.type = 'text'
        WHERE entry.source_id = ?
        """,
        (source_id,),
    ).fetchall():
        owner = campaign_custom_entry_key_owner(row["library_slug"], row["entry_key"])
        if owner is not None:
            known_slugs.add(owner)
        if row["owner_slug"] is not None:
            known_slugs.add(row["owner_slug"].strip())
    if any(slug and slug != campaign_slug and source_id_for_slug(slug) == source_id for slug in known_slugs):
        return None
    return source_id


class SystemsCustomEntryDenied(Exception):
    pass


class SystemsCustomEntryConflict(Exception):
    pass


def custom_entry_editor_basis(campaign_slug, actor, entry, override, source_state):
    return _editor_signature(
        "campaign-custom-entry-editor", campaign_slug, actor.id, actor.is_admin, asdict(entry),
        asdict(override) if override is not None else None,
        asdict(source_state) if source_state is not None else None,
    )


def custom_entry_reviewed_visibility(service, entry, override, source_state):
    if override is not None and override.visibility_override:
        return override.visibility_override
    if source_state is not None and source_state.is_enabled:
        return service.default_source_entry_visibility(source_state, entry.entry_type)
    return VISIBILITY_PRIVATE


@dataclass(frozen=True)
class CustomEntryReceipt:
    entry: SystemsEntryRecord
    override: CampaignEntryOverrideRecord | None
    visibility: str
    can_view_entry: bool


def require_idle_custom_entry_preparation():
    if get_db().in_transaction:
        raise RuntimeError("Systems save requires explicit joining of the caller transaction.")


def normalize_custom_entry_type(value):
    return re.sub(r"[^a-z0-9_]+", "", str(value or "").strip().lower())


def _fail(message):
    from .systems_service import SystemsPolicyValidationError

    raise SystemsPolicyValidationError(message)


@dataclass(frozen=True)
class _PreparedItemPage:
    ref: str
    record: object = None
    refusal: Exception | None = None


@dataclass(frozen=True)
class ItemRefreshTarget:
    page_ref: str
    title_slug: str
    matched_by_link: bool
    link_refs: tuple[str, ...]


@dataclass
class _CustomEntryWrite:
    service: object
    connection: object
    campaign_slug: str
    library: object
    source: object
    entry_key: str
    slug: str
    previous: object
    previous_override: object
    retain_visibility: bool
    refresh_policy: bool
    prepared_item_page: _PreparedItemPage | None
    effects: object
    active: bool = True


@contextmanager
def owned_custom_entry_write(
    service, campaign_slug, library, source, entry_key, slug, *,
    previous=None, previous_override=None, retain_visibility=False,
    refresh_policy=False, item_page=None, effects=None,
):
    connection = get_db()
    if not connection.in_transaction:
        raise RuntimeError("Custom entry save requires its owned transaction.")
    context = _CustomEntryWrite(
        service=service, connection=connection, campaign_slug=campaign_slug,
        library=library, source=source, entry_key=entry_key, slug=slug,
        previous=previous, previous_override=previous_override,
        retain_visibility=retain_visibility, refresh_policy=refresh_policy,
        prepared_item_page=item_page,
        effects=deepcopy(effects),
    )
    try:
        yield context
    finally:
        context.active = False


def require_custom_entry_write(context, service, campaign_slug):
    if (type(context) is not _CustomEntryWrite or not context.active
            or context.service is not service or context.connection is not get_db()
            or not context.connection.in_transaction
            or context.campaign_slug != campaign_slug
            or context.library.library_slug != context.source.library_slug
            or context.previous is not None and (
                context.previous.library_slug != context.library.library_slug
                or context.previous.source_id != context.source.source_id
                or context.previous.entry_key != context.entry_key
                or context.previous.slug != context.slug)):
        raise RuntimeError("Custom entry save context is no longer current or owned.")


def _prepare_item_page(service, campaign_slug, values, *, spell_edit, prepared_item_page):
    from .systems_service import SystemsPolicyValidationError

    page_ref = str(values.get("source_page_ref") or "").strip()
    if not page_ref:
        return None
    target_type = normalize_custom_entry_type(values.get("entry_type"))
    if target_type != "item" or len(page_ref) > 500:
        if spell_edit:
            _fail("Only item entries can link a bounded published item page reference.")
        return _PreparedItemPage(page_ref)
    try:
        page = (prepared_item_page if prepared_item_page is not None
                else service._get_campaign_item_page_record(campaign_slug, page_ref))
    except SystemsPolicyValidationError as refusal:
        if spell_edit:
            raise
        # Ordinary entry fields historically take precedence over a page reference refusal.
        return _PreparedItemPage(page_ref, refusal=refusal)
    if spell_edit and page is None:
        _fail("Choose a valid published item page before saving item mechanics.")
    return _PreparedItemPage(page_ref, page)


def checked_custom_item_page(context, page_ref):
    observed = context.prepared_item_page
    if observed is None or observed.ref != page_ref:
        raise RuntimeError("The owned custom entry save has no matching prepared item page.")
    if observed.refusal is not None:
        raise observed.refusal
    prepared = observed.record
    if prepared is None:
        return None

    # This read consumes the stored page without asking a legacy mirror to refresh.
    page_store = context.service.repository_store.page_store
    current = page_store.get_page_record(context.campaign_slug, page_ref, include_body=True)
    if (current is None or current.campaign_slug != prepared.campaign_slug
            or current.page_ref != prepared.page_ref or current.relative_path != prepared.relative_path
            or current.updated_at != prepared.updated_at or current.body_markdown != prepared.body_markdown
            or json.dumps(current.metadata, sort_keys=True) != json.dumps(prepared.metadata, sort_keys=True)):
        _fail("The published item page changed; reload before saving item mechanics.")
    return current


def custom_item_page_refs(entry):
    metadata = dict(entry.metadata or {})
    return tuple(str(metadata.get(field) or "").strip()
                 for field in ("linked_published_page_ref", "page_ref"))


def index_custom_items_by_page(entries):
    by_page = {}
    for entry in entries:
        if entry.entry_type == "item":
            for page_ref in custom_item_page_refs(entry):
                if page_ref:
                    by_page.setdefault(page_ref, entry)
    return by_page


def _check_item_refresh_target(service, campaign_slug, library, target, expected):
    states = service._build_campaign_source_states(campaign_slug, library)
    linked = service._custom_campaign_item_entries_by_linked_page(
        campaign_slug, source_states=states,
    ).get(target.page_ref)
    selected = linked or service.store.get_entry_by_slug(library.library_slug, target.title_slug)
    if ((linked is not None) != target.matched_by_link
            or (selected is None) != (expected is None)
            or selected is not None and (
                any(getattr(selected, field) != getattr(expected, field) for field in _IDENTITY_FIELDS)
                or custom_item_page_refs(selected) != target.link_refs)):
        _fail("The published item target changed; reload before refreshing item mechanics.")


def _reread_previous(service, library, expected, entry_key, slug, *, spell_edit, feature_edit):
    library_slug = library.library_slug
    by_slug = service.store.get_entry_by_slug(library_slug, slug)
    by_key = service.store.get_entry(library_slug, entry_key)
    if expected is None:
        if by_key is not None or by_slug is not None:
            _fail("That custom Systems entry slug is already in use.")
        return None
    if feature_edit and (by_slug is None or by_slug.entry_type != "feature"
                         or by_slug.library_slug != library_slug):
        _fail("That custom feature changed; reload before editing.")
    if (by_key is None or by_slug is None or by_key.id != by_slug.id
            or any(getattr(by_slug, field) != getattr(expected, field)
                   for field in _IDENTITY_FIELDS)):
        if spell_edit:
            _fail("That custom spell identity changed; reload before editing.")
        if feature_edit:
            _fail("That custom feature identity changed before the owned edit.")
        _fail("That custom Systems entry changed; reload before editing.")
    return by_slug


def _custom_entry_source_state(service, campaign_slug, source):
    if source is None:
        return None
    enabled = service.store.get_campaign_enabled_source(campaign_slug, source.source_id)
    if enabled is not None and enabled.library_slug != source.library_slug:
        enabled = None
    seed = service._campaign_source_seed_map(campaign_slug).get(source.source_id, {})
    return service._resolve_campaign_source_state(source, enabled, seed)


def _read_custom_entry_receipt(
    write: _CustomEntryWrite, entry: SystemsEntryRecord, is_admin: bool, floor: str,
) -> CustomEntryReceipt:
    # The common browsing helpers may seed a missing catalog source. Project
    # only from the reserved entry, current override, and existing source policy.
    from .auth import role_satisfies_visibility

    service = write.service
    override = service.store.get_campaign_entry_override(write.campaign_slug, entry.entry_key)
    source_id = entry.source_id.strip()
    source = write.source if source_id == write.source.source_id else service.store.get_source(
        write.library.library_slug, source_id,
    )
    state = _custom_entry_source_state(service, write.campaign_slug, source) if source_id else None

    visibility = custom_entry_reviewed_visibility(service, entry, override, state)
    browse_key = entry.entry_key.strip()
    browse_override = override if browse_key == entry.entry_key else service.store.get_campaign_entry_override(
        write.campaign_slug, browse_key,
    )
    is_disabled = (browse_key and browse_override is not None
                   and browse_override.library_slug == write.library.library_slug
                   and browse_override.is_enabled_override is False)
    can_view = is_admin
    if not can_view and state is not None and state.is_enabled and not is_disabled:
        effective = most_private_visibility(floor, service.clamp_visibility_for_source(state.source, visibility))
        can_view = role_satisfies_visibility("dm", effective)
    return CustomEntryReceipt(entry, override, visibility, can_view)


def save_custom_campaign_entry(
    service, campaign_slug, *, expected_library, source_id, entry_key, slug,
    expected_entry=None, prepared_item_page=None, item_refresh=None,
    ensure_custom_source=False, audit_source=None, prepare_receipt=None, expected_editor_basis=None, **values,
):
    """Reserve campaign writes, required audit and receipt after linked-page preparation."""
    from .auth import get_auth_store, load_campaign_management_state
    from .systems_feature_authoring import structured_feature_metadata
    from .systems_service import _systems_service_cache_clear
    from .systems_spell_authoring import structured_spell_metadata

    target_type = normalize_custom_entry_type(values["entry_type"])
    previous_type = expected_entry.entry_type if expected_entry is not None else ""
    spell_edit = previous_type == "spell" and expected_library.lower() == "dnd-5e"
    feature_edit = previous_type == target_type == "feature"
    item_page = _prepare_item_page(
        service, campaign_slug, values, spell_edit=spell_edit, prepared_item_page=prepared_item_page,
    )
    with systems_transaction():
        actor_id = values["actor_user_id"]
        if audit_source is not None or prepare_receipt is not None or expected_editor_basis is not None:
            authority = load_campaign_management_state(campaign_slug, actor_id, scope="systems")
            if authority is None:
                raise SystemsCustomEntryDenied("You do not have permission to manage Systems entries.")
            actor, defaults, configured = authority
            values["can_set_private"] = values["can_set_private"] and actor.is_admin
        service._require_writable_campaign_systems(campaign_slug)
        library = service.store.get_library(service.get_campaign_library_slug(campaign_slug))
        if library is None or library.library_slug != expected_library:
            _fail("That campaign Systems library changed before saving.")
        if item_refresh is not None:
            _check_item_refresh_target(service, campaign_slug, library, item_refresh, expected_entry)
        previous = _reread_previous(
            service, library, expected_entry, entry_key, slug,
            spell_edit=spell_edit, feature_edit=feature_edit,
        )
        if previous is not None and previous.entry_type != target_type:
            metadata = dict(previous.metadata or {})
            if spell_edit and structured_spell_metadata(metadata):
                _fail("Structured spell rules cannot be moved to another entry type by editing prose.")
            if previous.entry_type == "feature" and structured_feature_metadata(metadata):
                _fail("Structured feature mechanics cannot be moved to another entry type by editing prose.")

        if ensure_custom_source:
            service.ensure_campaign_custom_source(campaign_slug, actor_user_id=actor_id, connection=get_db())
        source = service.store.get_source(library.library_slug, source_id)
        previous_metadata = dict(previous.metadata or {}) if previous is not None else {}
        owner = str(previous_metadata.get("custom_campaign_slug") or "").strip()
        matching_owner = (owner == campaign_slug if owner
                          else source_id == service.get_campaign_custom_source_id(campaign_slug))
        if (source is None or source.license_class != "custom_campaign"
                or source.library_slug != library.library_slug or source.source_id != source_id
                or previous is not None and previous.source_id != source_id
                or not matching_owner
                or previous is not None and service.get_custom_campaign_entry_by_slug(campaign_slug, slug) is None):
            if feature_edit:
                _fail("Choose a feature owned by this campaign.")
            if spell_edit:
                _fail("Choose a spell owned by this campaign.")
            _fail("The custom Systems source is no longer available to this campaign.")

        override = service.store.get_campaign_entry_override(campaign_slug, entry_key)
        if override is not None:
            if previous is None:
                _fail("A conflicting override already occupies this custom Systems entry identity.")
            if override.library_slug != library.library_slug:
                if feature_edit:
                    _fail("That feature override belongs to another Systems library.")
                if spell_edit:
                    _fail("That spell override belongs to another library.")
                _fail("That custom entry override belongs to another Systems library.")

        if expected_editor_basis is not None:
            if previous is None:
                raise SystemsCustomEntryConflict()
            state = _custom_entry_source_state(service, campaign_slug, source)
            current_basis = custom_entry_editor_basis(campaign_slug, actor, previous, override, state)
            if not _matches_editor_signature(current_basis, expected_editor_basis):
                raise SystemsCustomEntryConflict()
            if not actor.is_admin and custom_entry_reviewed_visibility(service, previous, override, state) == VISIBILITY_PRIVATE:
                raise SystemsCustomEntryDenied("Ask an app admin to edit this entry while keeping it Private.")

        retain = previous is not None and not str(values.get("visibility") or "").strip()
        if retain:
            values["visibility"] = ((override.visibility_override if override is not None else None)
                                    or ("dm" if previous.dm_heavy else "players"))
        with owned_custom_entry_write(
            service, campaign_slug, library, source, entry_key, slug,
            previous=previous, previous_override=override, retain_visibility=retain,
            refresh_policy=not (spell_edit or feature_edit), item_page=item_page,
        ) as write:
            entry = service._save_custom_campaign_entry(campaign_slug, _write=write, **values)
            if audit_source is not None:
                action = "created" if previous is None else "updated"
                get_auth_store().insert_audit_event(
                    event_type=f"campaign_systems_custom_entry_{action}",
                    actor_user_id=actor_id, campaign_slug=campaign_slug,
                    metadata={
                        "entry_key": entry.entry_key, "entry_slug": entry.slug,
                        "entry_type": entry.entry_type, "source": audit_source,
                    },
                    commit=False,
                )
            receipt = entry
            if prepare_receipt is not None:
                floor = most_private_visibility(
                    configured.get("campaign", defaults["campaign"]),
                    configured.get("systems", defaults["systems"]),
                )
                receipt = prepare_receipt(_read_custom_entry_receipt(write, entry, actor.is_admin, floor))
    _systems_service_cache_clear()
    return receipt

