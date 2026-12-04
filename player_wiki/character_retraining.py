"""Prepare and publish a bounded Character retraining action."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from typing import Any, Callable

from .character_models import CharacterDefinition
from .character_spell_grants import NativeGrantCustody, canonical_digest, has_native_grants, publication_identity
from .character_store import CharacterStateConflictError
from .systems_models import SystemsEntryRecord


@dataclass(frozen=True, slots=True)
class RetrainingSaveOperations:
    apply_retraining: Callable[..., tuple[Any, Any, dict[str, int]]]
    finalize_definition: Callable[[CharacterDefinition], CharacterDefinition]
    merge_state: Callable[..., dict[str, Any]]
    get_systems_service: Callable[[], Any]
    publisher: Any


def save_native_retraining(
    campaign_slug: str,
    character_slug: str,
    record,
    values,
    context,
    campaign_page_records,
    optionalfeature_catalog,
    spell_catalog,
    item_catalog,
    *,
    expected_revision: int,
    actor_id: int,
    load_saved_context: Callable[[], dict[str, Any]],
    operations: RetrainingSaveOperations,
) -> None:
    if publish_ritual_retraining(
        record, values, context, campaign_page_records, spell_catalog,
        expected_revision=expected_revision, actor_id=actor_id,
        publisher=operations.publisher, load_saved_context=load_saved_context,
    ):
        return

    from .character_source_authority import build_reconciled_source_authority
    from .character_source_repair import load_verified_manual_actions, load_verified_numeric_actions
    from .committed_publication import active

    state_record = record.state_record
    definition, import_metadata, quantity_overrides = operations.apply_retraining(
        campaign_slug, record.definition, record.import_metadata,
        campaign_page_records=campaign_page_records,
        form_values=values,
        optionalfeature_catalog=optionalfeature_catalog,
        spell_catalog=spell_catalog,
        item_catalog=item_catalog,
        systems_service=operations.get_systems_service(),
        state=state_record.state or {},
        state_revision=state_record.revision,
        verified_manual_actions=load_verified_manual_actions(campaign_slug, character_slug),
        verified_numeric_actions=load_verified_numeric_actions(campaign_slug, character_slug),
    )
    definition = operations.finalize_definition(definition)
    prospective_authority = None
    if active():
        prospective_authority = build_reconciled_source_authority(
            definition=definition, state=state_record.state or {},
            state_revision=state_record.revision,
            systems_service=operations.get_systems_service(),
            campaign_page_records=campaign_page_records,
            verified_manual_actions=load_verified_manual_actions(campaign_slug, character_slug),
            verified_numeric_actions=load_verified_numeric_actions(campaign_slug, character_slug),
        )

    def resource_ids(character_definition):
        return {
            str(template.get("id") or "").strip()
            for template in character_definition.resource_templates or ()
            if str(template.get("id") or "").strip()
        }

    source_type = str((record.definition.source or {}).get("source_type") or "").strip()
    removed_resource_ids = (
        resource_ids(record.definition) - resource_ids(definition)
        if source_type and source_type != "native_character_builder" else set()
    )
    merged_state = operations.merge_state(
        definition, state_record.state, source_authority=prospective_authority,
        inventory_quantity_overrides=quantity_overrides,
        removed_resource_ids=removed_resource_ids,
    )
    operations.publisher.update(
        record, definition, import_metadata, merged_state,
        expected_revision=expected_revision, updated_by_user_id=actor_id,
    )


def _ritual_fields(row):
    return [
        field for field in row["choice_fields"]
        if (field.get("spell_source_mode") == "ritual_book"
            and field.get("spell_source_row_kind") == "feature"
            and field.get("spell_is_ritual") is True
            and not field.get("spell_access_type")
            and field.get("spell_source_row_id")
            and field["name"].startswith("custom_feature_spell_manager_"))
    ]


def _slot_annotation(row, field):
    from .character_editor import (
        _editor_spell_manager_built_field_prefix, _parse_editor_additional_spell_choice_field_identity,
    )

    prefix = _editor_spell_manager_built_field_prefix(_ritual_fields(row))
    category, spec, choice = _parse_editor_additional_spell_choice_field_identity(field["name"], prefix)
    return {
        "source_ref": row["page_ref"], "mode": "spell_manager_choice", "category": category,
        "spec_index": spec, "choice_index": choice, "mark": field["spell_mark"],
        "always_prepared": bool(field.get("spell_is_always_prepared")), "ritual": True,
    }


def _saved_ritual(definition, row, field):
    annotation = _slot_annotation(row, field)
    carried = [
        spell for spell in definition.spellcasting.get("spells", [])
        if spell.get("spell_source_row_id") == field["spell_source_row_id"]
    ]
    annotated = [spell for spell in carried if annotation in spell.get("campaign_option_sources", [])]
    if len(annotated) == 1:
        return annotated[0]
    if annotated or len(_ritual_fields(row)) != 1:
        return None
    # The builder wrote single-choice ritual books before there was per-slot
    # metadata. Qualify the raw owner here, then verify its actual creation
    # generation before allowing a replacement.
    options = {option["value"] for option in field["options"]}
    matches = [
        spell for spell in carried
        if (not spell.get("campaign_option_sources")
            and spell.get("spell_source_mode") == "ritual_book"
            and spell.get("mark") == field["spell_mark"]
            and (spell.get("systems_ref") or {}).get("slug") in options)
    ]
    return matches[0] if len(matches) == 1 else None


def restore_ritual_selections(definition, rows, submitted):
    """Keep displayed choices tied to the saved book, including older Create rows."""
    if definition.source.get("source_type") != "native_character_builder" or not has_native_grants(definition):
        return
    for row in rows:
        for field in _ritual_fields(row):
            if field["name"] not in submitted and not field.get("selected"):
                saved = _saved_ritual(definition, row, field)
                if saved is not None:
                    field["selected"] = (saved.get("systems_ref") or {}).get("slug", "")


def _verify_created_spell(record, spell, source_id, feature):
    from .character_source_repair import require_confirmed_native_grant_custody
    from .committed_source_store import _decode_mapping
    from .db import get_db
    from .character_editor import CharacterEditValidationError

    definition = record.definition
    witnesses = require_confirmed_native_grant_custody(record)
    genesis = get_db().execute(
        "SELECT primary_bytes FROM committed_source_generations WHERE campaign_slug=? "
        "AND object_kind='character' AND object_ref=? AND revision=1",
        (definition.campaign_slug, definition.character_slug),
    ).fetchone()
    created = (_decode_mapping(genesis["primary_bytes"]) if genesis is not None else None) or {}
    rows = [
        row for row in created.get("spellcasting", {}).get("spells", [])
        if row.get("spell_source_row_id") == source_id
    ]
    owners = [row for row in created.get("features", []) if row.get("id") == feature["id"]]
    manager = (owners[0].get("campaign_option") or {}).get("spell_manager") if len(owners) == 1 else None
    if (rows != [spell] or not isinstance(manager, dict) or manager.get("automatic_grants")
            or manager.get("source_options") or not any(
            isinstance(witness, NativeGrantCustody)
            and witness.origin[0] == "confirmed_native_creation"
            and witness.origin[1:3] == (definition.campaign_slug, definition.character_slug)
            for witness in witnesses)):
        raise CharacterEditValidationError("Refresh the ritual book after its original choice is confirmed.")


def _require_current_actor(actor_id, campaign_slug, character_slug):
    from flask import g, session
    from .auth import (
        AUTH_SESSION_KEY, can_access_campaign_scope, can_access_own_character, clear_campaign_visibility_cache,
        get_authenticated_user, get_auth_store, get_campaign_role, get_current_auth_source,
        get_current_session_record, get_current_user, has_session_mode_access,
    )

    actor, user = get_authenticated_user(), get_current_user()
    store = get_auth_store()
    current = store.get_user_by_id(actor_id)
    if (actor is None or user is None or actor.id != actor_id or user.id != actor_id
            or current is None or not current.is_active or current.auth_version != actor.auth_version
            or current.is_admin != actor.is_admin):
        raise CharacterStateConflictError("Retraining needs the current acting account.")
    role = get_campaign_role(campaign_slug)
    if not current.is_admin:
        membership = store.get_membership(actor_id, campaign_slug)
        if membership is None or membership.role != role:
            raise CharacterStateConflictError("Campaign membership changed before Retraining.")
    auth_source = get_current_auth_source()
    if auth_source == "api_token":
        observed = getattr(g, "current_api_token_record", None)
        current_token = store.get_api_token_by_id(observed.id) if observed is not None else None
        credential_current = current_token is not None and current_token.user_id == actor_id and current_token.is_active
    elif auth_source == "browser_session":
        observed = get_current_session_record()
        token = session.get(AUTH_SESSION_KEY)
        active_session = store.get_active_session(token) if isinstance(token, str) else None
        credential_current = (observed is not None and active_session is not None
                              and active_session.id == observed.id and active_session.user_id == actor_id)
    else:
        credential_current = False
    clear_campaign_visibility_cache(campaign_slug)
    if (not credential_current or not has_session_mode_access(campaign_slug, character_slug)
            or not (can_access_campaign_scope(campaign_slug, "characters")
                    or can_access_own_character(campaign_slug, character_slug))):
        raise CharacterStateConflictError("Character access changed before Retraining.")


@dataclass(frozen=True, slots=True)
class RitualRetrainingProof:
    actor_id: int
    source_revision: int
    state_revision: int
    before_digest: str
    after_digest: str
    pages: tuple[tuple[str, int, int], ...]
    entries: tuple[SystemsEntryRecord, ...]

    def recheck(self, record, definition, import_metadata, state, actor_id, operation_kind):
        from .auth import get_systems_service
        from .committed_publication import config, current

        before = record.definition
        campaign, character = before.campaign_slug, before.character_slug
        if (operation_kind != "interactive_update" or actor_id != self.actor_id
                or record.committed_revision != self.source_revision
                or record.state_record.revision != self.state_revision
                or canonical_digest(before.to_dict()) != self.before_digest
                or canonical_digest(definition.to_dict()) != self.after_digest
                or record.import_metadata.to_dict() != import_metadata.to_dict()
                or record.state_record.state != state):
            raise CharacterStateConflictError("The Retraining proof no longer matches this Character.")
        settings, _ = config(campaign)
        _require_current_actor(actor_id, campaign, character)
        for ref, revision, config_revision in self.pages:
            page = current(campaign, "page", ref)
            if page is None or page["revision"] != revision or settings["revision"] != config_revision:
                raise CharacterStateConflictError("The ritual book rules changed before Retraining.")
        service = get_systems_service()
        for entry in self.entries:
            if service.get_entry_for_character_read(campaign, entry.entry_key) != entry:
                raise CharacterStateConflictError("A ritual spell source changed before Retraining.")


def _spell_replacement(spell, row, field, selected, catalog):
    from .character_editor import (
        CharacterEditValidationError, _add_editor_campaign_option_spell, _resolve_spell_entry,
        _spell_payload_support_kwargs, _systems_ref_from_entry,
    )

    if selected not in {option["value"] for option in field["options"]}:
        raise CharacterEditValidationError("Choose a ritual from the current linked book.")
    new_entry = _resolve_spell_entry(selected, catalog)
    old_ref = publication_identity(spell["systems_ref"])
    old_entry = _resolve_spell_entry(old_ref["entry_key"], catalog)
    if (old_entry is None or new_entry is None
            or publication_identity(_systems_ref_from_entry(old_entry)) != old_ref):
        raise CharacterEditValidationError("The original and replacement rituals need current spell sources.")
    if new_entry.entry_key == old_entry.entry_key:
        return spell, (old_entry,)
    sources = spell.get("campaign_option_sources", [])
    annotation = _slot_annotation(row, field)
    if (sources and (sources != [annotation] or spell.get("has_base_spell") is not False)
            or spell.get("campaign_option_replaced_by")):
        raise CharacterEditValidationError("The existing ritual also has a source that needs separate review.")
    replacements = {}
    _add_editor_campaign_option_spell(
        replacements, selected_value=selected, spell_catalog=catalog, annotation=annotation,
        mark=annotation["mark"], is_ritual=True, is_always_prepared=annotation["always_prepared"],
        support_kwargs=_spell_payload_support_kwargs(field),
    )
    if len(replacements) != 1:
        raise CharacterEditValidationError("The chosen ritual needs an exact spell identity.")
    replacement = next(iter(replacements.values()))
    replacement["id"] = "spell:" + canonical_digest([
        replacement.get("class_row_id"), replacement["spell_source_row_id"],
        publication_identity(replacement["systems_ref"]),
    ])
    return replacement, (old_entry, new_entry)


def publish_ritual_retraining(record, values, context, campaign_page_records, spell_catalog, *,
                              expected_revision, actor_id, publisher, load_saved_context):
    """Use the normal publisher for exact spell-row changes and unchanged selections."""
    from .character_editor import CharacterEditValidationError
    from .committed_publication import active

    before = record.definition
    if not active() or before.source.get("source_type") != "native_character_builder" or not has_native_grants(before):
        return False
    rows = context.get("feature_rows", [])
    selected = [(row, field) for row in rows for field in _ritual_fields(row) if field["name"] in values]
    if not selected:
        return False
    ritual_names = {field["name"] for _, field in selected}
    submitted_names = {field["name"] for row in rows for field in row["choice_fields"]} & values.keys()
    other_names = submitted_names - ritual_names
    if other_names:
        saved_rows = load_saved_context()["feature_rows"]
        defaults = {field["name"]: field.get("selected") or "" for row in saved_rows for field in row["choice_fields"]}
        if any(values[name] != defaults.get(name, "") for name in other_names):
            return False

    payload = deepcopy(before.to_dict())
    spells = payload["spellcasting"]["spells"]
    pages = {}
    entries = {}
    replacements = {}
    for row, field in selected:
        ref = row["page_ref"]
        linked = [feature for feature in before.features if feature.get("page_ref") == ref]
        page = [page_record for page_record in campaign_page_records if page_record.page_ref == ref]
        spell = _saved_ritual(before, row, field)
        if (not ref or len(linked) != 1 or linked[0].get("id") != row["id"]
                or len(page) != 1 or spell is None or not spell.get("id") or spell["id"] in replacements):
            raise CharacterEditValidationError("The ritual choice needs an exact existing linked feature and spell.")
        if not spell.get("campaign_option_sources"):
            _verify_created_spell(record, spell, field["spell_source_row_id"], linked[0])
        replacement, retained_entries = _spell_replacement(spell, row, field, values[field["name"]], spell_catalog)
        replacements[spell["id"]] = deepcopy(replacement)
        pages[ref] = (ref, page[0].page.committed_revision, page[0].page.committed_config_revision)
        entries.update((entry.entry_key, entry) for entry in retained_entries)
    spells[:] = [replacements.get(spell.get("id"), spell) for spell in spells]
    if len({spell.get("id") for spell in spells}) != len(spells):
        raise CharacterEditValidationError("These ritual choices would give the book ambiguous spell identities.")
    definition = CharacterDefinition.from_dict(payload)
    if definition.to_dict() != payload:
        raise CharacterStateConflictError("Retraining cannot normalize unrelated Character fields.")
    proof = RitualRetrainingProof(actor_id, record.committed_revision, record.state_record.revision,
        canonical_digest(before.to_dict()), canonical_digest(payload), tuple(pages.values()),
        tuple(deepcopy(list(entries.values()))))
    publisher.update(
        record, definition, record.import_metadata, deepcopy(record.state_record.state),
        expected_revision=expected_revision, updated_by_user_id=actor_id,
        audit_event_type="character_native_edited", audit_actor_user_id=actor_id,
        audit_metadata={"source": "native_edit_confirmed"}, ritual_retraining_proof=proof,
    )
    return True
