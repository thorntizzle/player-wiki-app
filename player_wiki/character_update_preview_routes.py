from __future__ import annotations

from .character_ability_inputs import AbilityInputRecoveryRequired, require_resolved_ability_inputs
from .character_equipment_activation import ActivationPrerequisiteError
from .character_state_service import CharacterStateConflictError

from collections import Counter, defaultdict
from copy import deepcopy
from dataclasses import dataclass
from re import fullmatch, sub
import sys
from types import ModuleType
from typing import Any, Callable, Iterable, Mapping, Sequence

from flask import abort, current_app, redirect, render_template, request, url_for

from .auth import campaign_scope_access_required
from . import character_builder as _guided_builder
from . import character_builder_catalogs as _guided_builder_catalogs
from . import character_builder_static_bundle as _guided_static_bundle
from . import character_mechanics_projection as _guided_projection
from . import character_read_catalogs as _guided_read_catalogs
from . import character_read_foundation as _guided_read_foundation
from . import character_source_authority as _guided_authority
from . import character_source_repair as _guided_source_repair
from . import systems_service as _guided_systems
from ._native_read_policy import _capture_function_recipe, _function_recipe_matches
from .character_builder import (
    normalize_definition_with_prepared_native_foundation,
    prepare_native_derivation_foundation,
)
from .character_builder_catalogs import (
    _build_authoring_equipment_catalog,
    _build_scoped_spell_catalog,
    _sort_entries_for_builder,
)
from .csrf import CSRF_FIELD_NAME
from .character_update_adapters import (
    CampaignEquipmentAddIntent,
    CampaignFeatureGrantIntent,
    EquipmentSafeRelinkIntent,
    SourceAccessDecision,
    SystemsItemAddIntent,
    historical_numeric_delta_paths,
    _safe_relink_definition_change,
    _attack_identity,
    prepare_character_update_adapters,
)
from .character_update_apply import (
    CharacterUpdateApplyClassification,
    CharacterUpdateApplyEngine,
    CharacterUpdateRecompute,
    CharacterUpdateStaleError,
    canonical_digest,
)
from .character_update_planner import (
    ChangeKind,
    DiagnosticCode,
    OperationKind,
    PlanStatus,
    SemanticCategory,
    SourceIdentity,
    SourceKind,
    StateImpact,
    plan_character_update,
)


MAX_OPERATIONS = 128
MAX_SOURCE_IDENTITY_LENGTH = 512
MAX_FORM_CHOICE_LENGTH = 1600
MAX_QUANTITY = 999
_UNTITLED_SOURCE_LABEL = "Untitled source"

_INTENT_REVIEW = "review"
_INTENT_BACK = "back"
_INTENT_ADD_CHANGE = "add-change"
_INTENT_REMOVE_LAST = "remove-last-change"
_INTENT_CANCEL = "cancel"
_INTENT_APPLY = "apply"
_DRAFT_INTENTS = frozenset({_INTENT_BACK, _INTENT_ADD_CHANGE, _INTENT_REMOVE_LAST})
_POST_INTENTS = frozenset(
    {_INTENT_REVIEW, _INTENT_CANCEL, _INTENT_APPLY} | _DRAFT_INTENTS
)
_ROW_FIELD_PATTERN = r"operation_(0|[1-9][0-9]{0,2})_(choice|quantity)"

_CHOICE_GROUP_LABELS = {
    OperationKind.CAMPAIGN_FEATURE_GRANT: "Campaign features and boons",
    OperationKind.CAMPAIGN_EQUIPMENT_ADD: "Campaign equipment",
    OperationKind.SYSTEMS_ITEM_ADD: "Approved Systems items",
    OperationKind.EQUIPMENT_SAFE_RELINK: "Safe equipment relinks",
}

_OPERATION_LABELS = {
    OperationKind.NATIVE_RECONSTRUCTION: "Reconstruct native build on this Character",
    OperationKind.NATIVE_LANGUAGE_ELECTIVE_DECISION: "Review a source-owned language elective decision",
    OperationKind.CAMPAIGN_FEATURE_GRANT: "Grant campaign feature or boon",
    OperationKind.CAMPAIGN_EQUIPMENT_ADD: "Add campaign equipment",
    OperationKind.SYSTEMS_ITEM_ADD: "Add Systems item",
    OperationKind.EQUIPMENT_SAFE_RELINK: "Relink existing equipment",
}

_PLAN_STATUS_LABELS = {
    PlanStatus.READY: "Ready for a later apply workflow",
    PlanStatus.NO_OP: "No changes needed",
    PlanStatus.BLOCKED: "Blocked — inspect the diagnostics",
}

_STATE_IMPACT_LABELS = {
    StateImpact.PRESERVE_EXACT: "Existing Character state will stay exactly as it is.",
    StateImpact.RECONCILE_REQUIRED: (
        "Applying once will add only the reviewed resource or inventory state."
    ),
}

_OUTCOME_PRESENTATION = {
    CharacterUpdateApplyClassification.CONFIRMED_APPLIED: {
        "heading": "Update confirmed",
        "message": "Authoritative readback confirmed this Character update.",
        "scope_heading": "Confirmed update scope",
        "tone": "success",
        "status_code": 200,
    },
    CharacterUpdateApplyClassification.UNCHANGED: {
        "heading": "No changes needed",
        "message": "The reviewed operations already match this Character.",
        "scope_heading": "Reviewed scope",
        "tone": "neutral",
        "status_code": 200,
    },
    CharacterUpdateApplyClassification.REFUSED_STALE: {
        "heading": "Review no longer current",
        "message": "No update was applied because the reviewed inputs changed.",
        "scope_heading": "Reviewed scope",
        "tone": "warning",
        "status_code": 409,
    },
    CharacterUpdateApplyClassification.FAILED: {
        "heading": "Update not applied",
        "message": "The update failed before publication; no reviewed change was applied.",
        "scope_heading": "Reviewed scope",
        "tone": "error",
        "status_code": 500,
    },
    CharacterUpdateApplyClassification.REFUSED_PREREQUISITE: {
        "heading": "Equipment activation needs repair",
        "message": "No update was applied because the existing equipment activation is incompatible with this reconstruction. Review its physical owners and activation state with a campaign manager.",
        "scope_heading": "Reviewed scope",
        "tone": "warning",
        "status_code": 409,
    },
    CharacterUpdateApplyClassification.UNCERTAIN: {
        "heading": "Outcome not confirmed",
        "message": (
            "The app could not confirm whether publication completed. "
            "Inspect the current Character before doing anything else."
        ),
        "scope_heading": "Reviewed scope — not confirmed",
        "tone": "warning",
        "status_code": 503,
    },
}

_DIAGNOSTIC_MESSAGES = {
    DiagnosticCode.INVALID_INPUT: "The proposed operation is outside the supported update contract.",
    DiagnosticCode.UNSUPPORTED_SYSTEM: "Only DND-5E characters can use this preview.",
    DiagnosticCode.UNSUPPORTED_OPERATION: "One operation is not supported by this preview.",
    DiagnosticCode.UNSUPPORTED_VERSION: "One operation uses an unsupported preview version.",
    DiagnosticCode.SOURCE_POLICY_FAILED: "A selected source is no longer eligible or visible.",
    DiagnosticCode.AMBIGUOUS_SOURCE: "A selected source no longer has one exact match.",
    DiagnosticCode.CHOICE_BEARING: "That grant needs additional choices in a separate editor.",
    DiagnosticCode.DUPLICATE_OPERATION: "The same operation was selected more than once.",
    DiagnosticCode.CONFLICTING_INTENT: "Multiple operations target the same character entry.",
    DiagnosticCode.IDENTITY_COLLISION: "The proposed change conflicts with an existing character entry.",
    DiagnosticCode.MISSING_DEPENDENCY: "An operation dependency is missing.",
    DiagnosticCode.SELF_DEPENDENCY: "An operation cannot depend on itself.",
    DiagnosticCode.OUT_OF_REQUEST_DEPENDENCY: "An operation depends on content outside this preview.",
    DiagnosticCode.CYCLIC_DEPENDENCY: "The proposed operations contain a dependency cycle.",
    DiagnosticCode.MISSING_WHOLE_STATE: "A complete character-state snapshot is required.",
    DiagnosticCode.MUTABLE_STATE_HAZARD: "The proposed change could alter existing mutable state.",
    DiagnosticCode.AMBIGUOUS_RELINK: "The equipment relink is no longer an exact safe match.",
    DiagnosticCode.ADAPTER_FAILED: "The native character adapter could not prepare this operation.",
    DiagnosticCode.DERIVATION_FAILED: "Native DND-5E derivation could not preview this update.",
    DiagnosticCode.DERIVATION_WARNING: "Native DND-5E derivation reported an unresolved warning.",
    DiagnosticCode.PROJECTION_FAILED: "The semantic preview could not be projected safely.",
    DiagnosticCode.PROJECTION_WARNING: "The semantic preview reported an unresolved warning.",
    DiagnosticCode.STATE_IMPACT_FAILED: "State impact could not be projected safely.",
    DiagnosticCode.STATE_IMPACT_WARNING: "State impact reported an unresolved warning.",
    DiagnosticCode.STATE_IMPACT_HAZARD: "The preview found a mutable-state hazard.",
    DiagnosticCode.STATE_IMPACT_MISMATCH: "The projected state change exceeded the eligible envelope.",
    DiagnosticCode.INVALID_SEMANTIC_DIFF: "The semantic preview returned an unsupported change summary.",
    DiagnosticCode.UNEXPLAINED_SEMANTIC_CHANGE: "The preview found a change not explained by the selected operations.",
}


@dataclass(frozen=True)
class CharacterUpdatePreviewRouteDependencies:
    load_character_context: Callable[..., tuple[object, object]]
    can_manage_campaign_session: Callable[..., bool]
    get_authenticated_user: Callable[..., object | None]
    get_current_auth_source: Callable[..., str]
    is_dnd_5e_system: Callable[..., bool]
    redirect_unsupported_native_character_tools: Callable[..., object]
    get_systems_service: Callable[..., object]
    list_builder_campaign_page_records: Callable[..., list[object]]
    list_visible_character_page_records: Callable[..., list[object]]
    list_enabled_systems_items: Callable[..., list[object]]
    list_enabled_systems_entries: Callable[..., list[object]]
    can_access_campaign_systems_entry: Callable[..., bool]
    build_campaign_page_character_option: Callable[..., Mapping[str, Any] | None]
    campaign_page_option_allowed: Callable[..., bool]
    campaign_option_is_choice_bearing: Callable[..., bool]
    systems_item_is_approved: Callable[..., bool]
    character_definition_from_dict: Callable[..., object]
    prepare_native_derivation_foundation: Callable[..., object]
    normalize_definition_with_prepared_native_foundation: Callable[..., object]
    merge_state_with_definition: Callable[..., Mapping[str, Any]]
    prepare_character_update_adapters: Callable[..., object]
    plan_character_update: Callable[..., object]
    load_character_apply_context: Callable[..., tuple[object, object] | None]
    character_update_apply_engine: CharacterUpdateApplyEngine
    prepare_campaign_systems_entry_access: Callable[..., Callable[[str], bool]] | None = None
    ordinary_review_authority_provider: Callable[..., object] | None = None


@dataclass(frozen=True, slots=True)
class _UpdateChoice:
    value: str
    kind: OperationKind
    label: str
    source_kind: SourceKind
    source_value: str
    target_id: str
    quantity_supported: bool


@dataclass(frozen=True, slots=True)
class _SourceFoundation:
    systems_service: object
    campaign_page_records: tuple[object, ...]
    authority_page_records: tuple[object, ...]
    systems_entries: tuple[object, ...]
    choices: tuple[_UpdateChoice, ...]


def _single_value(name: str) -> str | None:
    values = request.form.getlist(name)
    if len(values) != 1:
        return None
    return str(values[0])


def _has_only_structural_form_fields() -> bool:
    if len(request.form) > (MAX_OPERATIONS * 2) + 3:
        return False
    for name in request.form.keys():
        if name in {CSRF_FIELD_NAME, "intent", "operation_count"}:
            continue
        if fullmatch(_ROW_FIELD_PATTERN, str(name)) is None:
            return False
    return all(len(request.form.getlist(name)) == 1 for name in request.form.keys())


def _has_only_apply_form_fields() -> bool:
    return set(request.form.keys()) == {CSRF_FIELD_NAME, "intent", "review_token"} and all(
        len(request.form.getlist(name)) == 1 for name in request.form.keys()
    )


def _stable_target_id(prefix: str, source_value: str) -> str:
    source_slug = sub(r"[^a-z0-9]+", "-", source_value.casefold()).strip("-")
    if not source_slug:
        return ""
    target = f"{prefix}-{source_slug}"
    return target if len(target) <= MAX_SOURCE_IDENTITY_LENGTH else ""


def _choice_value(
    kind: OperationKind,
    source_kind: SourceKind,
    source_value: str,
    target_id: str,
) -> str:
    return canonical_digest(
        {
            "kind": kind.value,
            "source_kind": source_kind.value,
            "source_value": source_value,
            "target_id": target_id,
        }
    )


def _page_ref(record: object) -> str:
    return str(getattr(record, "page_ref", "") or "").strip()


def _page_title(record: object) -> str:
    page = getattr(record, "page", None)
    return str(getattr(page, "title", "") or "").strip()


def _entry_key(entry: object) -> str:
    return str(getattr(entry, "entry_key", "") or "").strip()


def _entry_title(entry: object) -> str:
    return str(getattr(entry, "title", "") or "").strip()


def _new_choice(
    *,
    kind: OperationKind,
    label: str,
    source_kind: SourceKind,
    source_value: str,
    target_id: str,
    quantity_supported: bool,
) -> _UpdateChoice | None:
    if (
        not source_value
        or len(source_value) > MAX_SOURCE_IDENTITY_LENGTH
        or not target_id
        or len(target_id) > MAX_SOURCE_IDENTITY_LENGTH
    ):
        return None
    value = _choice_value(kind, source_kind, source_value, target_id)
    if len(value) > MAX_FORM_CHOICE_LENGTH:
        return None
    return _UpdateChoice(
        value=value,
        kind=kind,
        label=label or _UNTITLED_SOURCE_LABEL,
        source_kind=source_kind,
        source_value=source_value,
        target_id=target_id,
        quantity_supported=quantity_supported,
    )


def _unlinked_equipment_targets(record: object) -> list[tuple[str, str]]:
    state = dict(getattr(getattr(record, "state_record", None), "state", {}) or {})
    inventory_counts = Counter(
        str(row.get("catalog_ref") or row.get("id") or "").strip()
        for row in list(state.get("inventory") or []) if isinstance(row, Mapping)
    )

    targets = []
    definition = getattr(record, "definition", None)
    for raw_equipment in list(getattr(definition, "equipment_catalog", None) or []):
        equipment = dict(raw_equipment) if isinstance(raw_equipment, Mapping) else {}
        equipment_id = str(equipment.get("id") or "").strip()
        equipment_name = str(equipment.get("name") or "").strip()
        if (
            not equipment_id
            or len(equipment_id) > MAX_SOURCE_IDENTITY_LENGTH
            or not equipment_name
            or equipment.get("page_ref")
            or equipment.get("systems_ref")
            or inventory_counts[equipment_id] != 1
        ):
            continue
        targets.append((equipment_id, equipment_name))
    return targets


def _submitted_add_targets(
    submitted_choices: frozenset[str],
    source_kind: SourceKind,
    sources: Iterable[str],
) -> dict[str, str]:
    """Match add identities before qualifying their source choices."""
    if source_kind is SourceKind.CAMPAIGN_PAGE:
        add_kinds = (
            (OperationKind.CAMPAIGN_FEATURE_GRANT, "campaign-feature"),
            (OperationKind.CAMPAIGN_EQUIPMENT_ADD, "campaign-item"),
        )
    else:
        add_kinds = ((OperationKind.SYSTEMS_ITEM_ADD, "systems-item"),)
    matched = {}
    for source in sources:
        if not source:
            continue
        for kind, prefix in add_kinds:
            target = _stable_target_id(prefix, source)
            if target:
                choice = _choice_value(kind, source_kind, source, target)
                if choice in submitted_choices:
                    matched[choice] = target
    return matched


def _build_source_foundation(
    dependencies: CharacterUpdatePreviewRouteDependencies,
    campaign_slug: str,
    campaign: object,
    record: object,
    *,
    operations: Sequence[Mapping[str, Any]] | None = None,
    submitted_choices: frozenset[str] | None = None,
) -> _SourceFoundation:
    equipment_targets = _unlinked_equipment_targets(record)
    prepare_access = dependencies.prepare_campaign_systems_entry_access
    can_access_entry = (
        prepare_access(campaign_slug, campaign) if prepare_access is not None
        else lambda entry_slug: dependencies.can_access_campaign_systems_entry(campaign_slug, entry_slug)
    )
    page_records = tuple(
        dependencies.list_builder_campaign_page_records(campaign_slug, campaign)
    )
    authority_page_records = tuple(
        dependencies.list_visible_character_page_records(campaign_slug, campaign)
    )
    systems_service = dependencies.get_systems_service()
    candidate_pages = page_records
    if operations is None and submitted_choices is None:
        systems_entries = dependencies.list_enabled_systems_items(systems_service, campaign_slug)
    else:
        add_targets = {
            str(operation["target_id"]) for operation in operations or ()
            if operation["kind"] != OperationKind.EQUIPMENT_SAFE_RELINK.value
        }
        if submitted_choices is None:
            relink_ids = {
                str(operation["target_id"]) for operation in operations or ()
                if operation["kind"] == OperationKind.EQUIPMENT_SAFE_RELINK.value
            }
            equipment_targets = [(target, name) for target, name in equipment_targets if target in relink_ids]
            matched_adds = {}
        else:
            matched_adds = _submitted_add_targets(
                submitted_choices, SourceKind.CAMPAIGN_PAGE,
                (_page_ref(page) for page in page_records if _page_title(page)),
            )
            add_targets.update(matched_adds.values())

        systems_entries = []
        if (submitted_choices is not None or equipment_targets
                or any(target.startswith("systems-item-") for target in add_targets)):
            def select_entry_ids(identities: list[tuple[int, str, str]]) -> set[int]:
                items = [
                    (entry_id, _stable_target_id("systems-item", key.strip()), title.strip() or _UNTITLED_SOURCE_LABEL)
                    for entry_id, key, title in identities
                ]
                if submitted_choices is not None:
                    matched_adds.update(_submitted_add_targets(
                        submitted_choices, SourceKind.SYSTEMS_ENTRY, (key.strip() for _, key, _ in identities),
                    ))
                    add_targets.update(matched_adds.values())
                # An unresolved opaque value can be a relink. Materialize
                # exact-title contenders and check eligibility before forming
                # a relink value. Duplicate titles never require a Cartesian
                # search over candidate items and retained equipment.
                relink_names = (
                    {name for _, name in equipment_targets}
                    if submitted_choices is None or submitted_choices.difference(matched_adds)
                    else set()
                )
                targets = add_targets | {target for _, target, title in items if title in relink_names}
                return {entry_id for entry_id, target, _ in items if target in targets}

            systems_entries = _sort_entries_for_builder(
                systems_service.select_enabled_entries_for_campaign(
                    campaign_slug, entry_type="item", select_entry_ids=select_entry_ids,
                )
            )
        if submitted_choices is not None and not submitted_choices.difference(matched_adds):
            equipment_targets = []
        relink_names = {name for _, name in equipment_targets}
        # Relink candidates also compete with other add sources that normalize
        # to the same target, including an eligible row with a different title.
        page_item_targets = add_targets | {
            _stable_target_id("campaign-item", _page_ref(page))
            for page in page_records if _page_title(page) in relink_names
        }
        candidate_pages = tuple(
            page for page in page_records
            if _stable_target_id("campaign-feature", _page_ref(page)) in add_targets
            or _stable_target_id("campaign-item", _page_ref(page)) in page_item_targets
        )

    feature_choices: list[_UpdateChoice] = []
    campaign_item_choices: list[_UpdateChoice] = []
    for page_record in candidate_pages:
        page_ref = _page_ref(page_record)
        title = _page_title(page_record)
        if not page_ref or not title:
            continue
        page = getattr(page_record, "page", None)
        section = str(getattr(page, "section", "") or "").strip()
        option = dict(
            dependencies.build_campaign_page_character_option(
                page_record,
                default_kind="item" if section == "Items" else "feature",
            )
            or {}
        )
        if dependencies.campaign_option_is_choice_bearing(option):
            continue
        if dependencies.campaign_page_option_allowed(
            page_record,
            field_kind="campaign_page_feature",
            campaign_option=option,
        ):
            choice = _new_choice(
                kind=OperationKind.CAMPAIGN_FEATURE_GRANT,
                label=title,
                source_kind=SourceKind.CAMPAIGN_PAGE,
                source_value=page_ref,
                target_id=_stable_target_id("campaign-feature", page_ref),
                quantity_supported=False,
            )
            if choice is not None:
                feature_choices.append(choice)
        if dependencies.campaign_page_option_allowed(
            page_record,
            field_kind="campaign_page_item",
            campaign_option=option,
        ):
            choice = _new_choice(
                kind=OperationKind.CAMPAIGN_EQUIPMENT_ADD,
                label=title,
                source_kind=SourceKind.CAMPAIGN_PAGE,
                source_value=page_ref,
                target_id=_stable_target_id("campaign-item", page_ref),
                quantity_supported=True,
            )
            if choice is not None:
                campaign_item_choices.append(choice)

    systems_item_choices: list[_UpdateChoice] = []
    retained_systems_entries: list[object] = []
    for entry in systems_entries:
        if str(getattr(entry, "entry_type", "") or "").strip().casefold() != "item":
            continue
        entry_key = _entry_key(entry)
        entry_slug = str(getattr(entry, "slug", "") or "").strip()
        if (
            not entry_key
            or not entry_slug
            or not can_access_entry(entry_slug)
            or not dependencies.systems_item_is_approved(entry)
        ):
            continue
        choice = _new_choice(
            kind=OperationKind.SYSTEMS_ITEM_ADD,
            label=_entry_title(entry),
            source_kind=SourceKind.SYSTEMS_ENTRY,
            source_value=entry_key,
            target_id=_stable_target_id("systems-item", entry_key),
            quantity_supported=True,
        )
        if choice is not None:
            systems_item_choices.append(choice)
            retained_systems_entries.append(entry)

    add_choices = feature_choices + campaign_item_choices + systems_item_choices
    target_counts = Counter(choice.target_id for choice in add_choices)
    add_choices = [
        choice for choice in add_choices if target_counts[choice.target_id] == 1
    ]
    feature_choices = [
        choice
        for choice in add_choices
        if choice.kind is OperationKind.CAMPAIGN_FEATURE_GRANT
    ]
    campaign_item_choices = [
        choice
        for choice in add_choices
        if choice.kind is OperationKind.CAMPAIGN_EQUIPMENT_ADD
    ]
    systems_item_choices = [
        choice for choice in add_choices if choice.kind is OperationKind.SYSTEMS_ITEM_ADD
    ]

    relink_choices: list[_UpdateChoice] = []
    items_by_title: dict[str, list[_UpdateChoice]] = defaultdict(list)
    if equipment_targets:
        for choice in campaign_item_choices + systems_item_choices:
            items_by_title[choice.label].append(choice)
    for equipment_id, equipment_name in equipment_targets:
        matching_sources = items_by_title.get(equipment_name, ())
        if len(matching_sources) != 1:
            continue
        source_choice = matching_sources[0]
        relink = _new_choice(
            kind=OperationKind.EQUIPMENT_SAFE_RELINK,
            label=f"{equipment_name} — {source_choice.label}",
            source_kind=source_choice.source_kind,
            source_value=source_choice.source_value,
            target_id=equipment_id,
            quantity_supported=False,
        )
        if relink is not None:
            relink_choices.append(relink)

    choices = tuple(
        sorted(
            feature_choices
            + campaign_item_choices
            + systems_item_choices
            + relink_choices,
            key=lambda choice: (
                tuple(_CHOICE_GROUP_LABELS).index(choice.kind),
                choice.label.casefold(),
                choice.value,
            ),
        )
    )
    retained_entry_keys = {
        choice.source_value
        for choice in choices
        if choice.source_kind is SourceKind.SYSTEMS_ENTRY
    }
    return _SourceFoundation(
        systems_service,
        page_records,
        authority_page_records,
        tuple(
            entry
            for entry in retained_systems_entries
            if _entry_key(entry) in retained_entry_keys
        ),
        choices,
    )


def _empty_rows(count: int) -> list[dict[str, str]]:
    return [
        {"index": str(index), "choice": "", "quantity": "1"}
        for index in range(count)
    ]


def _parse_form(
    choice_index: Mapping[str, _UpdateChoice] | None,
    *,
    require_complete: bool,
) -> tuple[str, list[dict[str, str]], dict[str, str], str | None]:
    errors: dict[str, str] = {}
    first_error: str | None = None

    def add_error(field_id: str, message: str) -> None:
        nonlocal first_error
        if field_id not in errors:
            errors[field_id] = message
        if first_error is None:
            first_error = field_id

    raw_count = _single_value("operation_count")
    count_value = (
        raw_count
        if raw_count is not None and fullmatch(r"[0-9]{1,3}", raw_count)
        else "1"
    )
    if (
        raw_count is None
        or fullmatch(r"[1-9][0-9]{0,2}", raw_count) is None
        or not 1 <= int(raw_count) <= MAX_OPERATIONS
    ):
        count = 1
        add_error(
            "operation-count",
            f"The update must have between 1 and {MAX_OPERATIONS} changes.",
        )
    else:
        count = int(raw_count)

    allowed_names = {CSRF_FIELD_NAME, "intent", "operation_count"}
    allowed_names.update(
        f"operation_{index}_{suffix}"
        for index in range(count)
        for suffix in ("choice", "quantity")
    )
    if set(request.form.keys()) - allowed_names:
        add_error(
            "operation-count",
            "The submitted form contained fields outside this preview.",
        )

    rows: list[dict[str, str]] = []
    for index in range(count):
        choice_name = f"operation_{index}_choice"
        quantity_name = f"operation_{index}_quantity"
        choice_field_id = f"operation-{index}-choice"
        quantity_field_id = f"operation-{index}-quantity"

        raw_choice = _single_value(choice_name)
        choice_value = str(raw_choice or "")
        if (
            raw_choice is None
            or len(choice_value) > MAX_FORM_CHOICE_LENGTH
            or "\x00" in choice_value
        ):
            choice_value = ""
            add_error(choice_field_id, "Choose one available operation.")
        elif (
            choice_index is not None
            and choice_value
            and choice_value not in choice_index
        ):
            choice_value = ""
            add_error(
                choice_field_id,
                "That source is no longer available. Choose a current option.",
            )
        elif require_complete and not choice_value:
            add_error(choice_field_id, "Choose one available operation.")

        raw_quantity = _single_value(quantity_name)
        quantity_value = (
            raw_quantity
            if raw_quantity is not None
            and len(raw_quantity) <= 3
            and "\x00" not in raw_quantity
            else "1"
        )
        if (
            raw_quantity is None
            or len(raw_quantity) > 3
            or "\x00" in raw_quantity
            or fullmatch(r"[1-9][0-9]*", raw_quantity) is None
            or int(raw_quantity) > MAX_QUANTITY
        ):
            add_error(
                quantity_field_id,
                f"Enter a whole-number quantity from 1 to {MAX_QUANTITY}.",
            )

        rows.append(
            {
                "index": str(index),
                "choice": choice_value,
                "quantity": quantity_value,
            }
        )

    for name in request.form.keys():
        if len(request.form.getlist(name)) != 1:
            add_error(
                "operation-count",
                "Each preview field must be submitted exactly once.",
            )
            break
    return count_value, rows, errors, first_error


def _validate_row_choices(
    rows: Sequence[Mapping[str, str]],
    choice_index: Mapping[str, _UpdateChoice],
    errors: Mapping[str, str],
    first_error: str | None,
    *,
    require_complete: bool,
) -> tuple[list[dict[str, str]], dict[str, str], str | None]:
    validated_rows = [dict(row) for row in rows]
    validated_errors = dict(errors)
    validated_first_error = first_error
    for index, row in enumerate(validated_rows):
        choice_value = str(row.get("choice") or "")
        field_id = f"operation-{index}-choice"
        if choice_value and choice_value not in choice_index:
            row["choice"] = ""
            validated_errors.setdefault(
                field_id,
                "That source is no longer available. Choose a current option.",
            )
            if validated_first_error is None:
                validated_first_error = field_id
        elif require_complete and not choice_value:
            validated_errors.setdefault(
                field_id,
                "Choose one available operation.",
            )
            if validated_first_error is None:
                validated_first_error = field_id
    return validated_rows, validated_errors, validated_first_error


def _choice_groups(choices: Sequence[_UpdateChoice]) -> list[dict[str, object]]:
    return [
        {
            "kind": kind.value,
            "label": label,
            "choices": [choice for choice in choices if choice.kind is kind],
        }
        for kind, label in _CHOICE_GROUP_LABELS.items()
    ]


def _intents_for_rows(
    rows: Sequence[Mapping[str, str]],
    choice_index: Mapping[str, _UpdateChoice],
) -> tuple[object, ...]:
    intents: list[object] = []
    for row in rows:
        choice = choice_index[str(row["choice"])]
        quantity = int(str(row["quantity"]))
        if choice.kind is OperationKind.CAMPAIGN_FEATURE_GRANT:
            intents.append(
                CampaignFeatureGrantIntent(choice.source_value, choice.target_id)
            )
        elif choice.kind is OperationKind.CAMPAIGN_EQUIPMENT_ADD:
            intents.append(
                CampaignEquipmentAddIntent(
                    choice.source_value,
                    choice.target_id,
                    quantity,
                )
            )
        elif choice.kind is OperationKind.SYSTEMS_ITEM_ADD:
            intents.append(
                SystemsItemAddIntent(
                    choice.source_value,
                    choice.target_id,
                    quantity,
                )
            )
        else:
            intents.append(
                EquipmentSafeRelinkIntent(
                    choice.target_id,
                    SourceIdentity(choice.source_kind, choice.source_value),
                )
            )
    return tuple(intents)


def _normalized_operations(
    rows: Sequence[Mapping[str, str]],
    choice_index: Mapping[str, _UpdateChoice],
) -> tuple[dict[str, object], ...]:
    return tuple(
        {
            "kind": choice_index[str(row["choice"])].kind.value,
            "source_kind": choice_index[str(row["choice"])].source_kind.value,
            "source_value": choice_index[str(row["choice"])].source_value,
            "target_id": choice_index[str(row["choice"])].target_id,
            "quantity": int(str(row["quantity"])),
        }
        for row in rows
    )


def _rows_for_normalized_operations(
    operations: Sequence[Mapping[str, Any]],
    choices: Sequence[_UpdateChoice],
) -> list[dict[str, str]]:
    by_identity = {
        (
            choice.kind.value,
            choice.source_kind.value,
            choice.source_value,
            choice.target_id,
        ): choice
        for choice in choices
    }
    rows: list[dict[str, str]] = []
    for index, operation in enumerate(operations):
        identity = (
            str(operation.get("kind") or ""),
            str(operation.get("source_kind") or ""),
            str(operation.get("source_value") or ""),
            str(operation.get("target_id") or ""),
        )
        choice = by_identity.get(identity)
        quantity = operation.get("quantity")
        if (
            choice is None
            or isinstance(quantity, bool)
            or not isinstance(quantity, int)
            or not 1 <= quantity <= MAX_QUANTITY
            or (not choice.quantity_supported and quantity != 1)
        ):
            raise CharacterUpdateStaleError("Reviewed operations changed.")
        rows.append(
            {
                "index": str(index),
                "choice": choice.value,
                "quantity": str(quantity),
            }
        )
    if not rows or len(rows) > MAX_OPERATIONS:
        raise CharacterUpdateStaleError("Reviewed operations changed.")
    return rows


def _source_digest(
    foundation: _SourceFoundation,
    selected_choices: Sequence[_UpdateChoice],
    authority_snapshot_digest: str,
    *,
    scoped_config_revision: int | None = None,
) -> str:
    selected_sources = {(choice.source_kind, choice.source_value) for choice in selected_choices}
    page_rows = []
    for record in foundation.campaign_page_records:
        if (SourceKind.CAMPAIGN_PAGE, _page_ref(record)) not in selected_sources:
            continue
        page = getattr(record, "page", None)
        page_rows.append(
            {
                "page_ref": _page_ref(record),
                "relative_path": str(getattr(record, "relative_path", "") or ""),
                "metadata": dict(getattr(record, "metadata", {}) or {}),
                "body_markdown": str(getattr(record, "body_markdown", "") or ""),
                "updated_at": str(getattr(record, "updated_at", "") or ""),
                "committed_revision": getattr(page, "committed_revision", None),
                "page": {
                    "title": str(getattr(page, "title", "") or ""),
                    "section": str(getattr(page, "section", "") or ""),
                    "subsection": str(getattr(page, "subsection", "") or ""),
                },
            }
        )
    systems_rows = []
    for entry in foundation.systems_entries:
        if (SourceKind.SYSTEMS_ENTRY, _entry_key(entry)) not in selected_sources:
            continue
        updated_at = getattr(entry, "updated_at", None)
        systems_rows.append(
            {
                "entry_key": _entry_key(entry),
                "entry_type": str(getattr(entry, "entry_type", "") or ""),
                "slug": str(getattr(entry, "slug", "") or ""),
                "title": _entry_title(entry),
                "source_id": str(getattr(entry, "source_id", "") or ""),
                "metadata": dict(getattr(entry, "metadata", {}) or {}),
                "body": getattr(entry, "body", None),
                "rendered_html": str(getattr(entry, "rendered_html", "") or ""),
                "updated_at": (
                    updated_at.isoformat()
                    if hasattr(updated_at, "isoformat")
                    else str(updated_at or "")
                ),
            }
        )
    basis = {
        "basis": "ordinary-guided-selection-v1",
        "authority_snapshot": authority_snapshot_digest,
    } if scoped_config_revision is None else {
        "basis": "ordinary-guided-selection-v2",
        "config_revision": scoped_config_revision,
    }
    return canonical_digest({
        **basis, "pages": page_rows, "systems": sorted(systems_rows, key=canonical_digest),
    })


def _policy_digest(selected_choices: Sequence[_UpdateChoice]) -> str:
    return canonical_digest(
        [
            {
                "kind": choice.kind.value,
                "source_kind": choice.source_kind.value,
                "source_value": choice.source_value,
                "target_id": choice.target_id,
                "quantity_supported": choice.quantity_supported,
            }
            for choice in selected_choices
        ]
    )


_GUIDED_REVIEW_MODULES = sys.modules
_GUIDED_REVIEW_PROJECTION = tuple(
    (module, module.__name__, tuple((name, _capture_function_recipe(vars(module).get(name))) for name in names))
    for module, names in (
        (_guided_builder, ("prepare_native_derivation_foundation", "normalize_definition_with_prepared_native_foundation",
                           "_effective_item_catalog_for_definition", "_build_common_builder_static_bundle")),
        (_guided_builder_catalogs, ("_build_authoring_equipment_catalog", "_build_scoped_spell_catalog")),
        (_guided_static_bundle, ("_build_builder_bundle_contents",)),
        (_guided_projection, ("build_character_numeric_projection", "build_effective_character_values")),
        (_guided_read_catalogs, ("read_catalog_source", "_ordinary_provider_policy")),
        (_guided_read_foundation, ("normalize_read_facade", "build_read_item_catalog", "build_read_spell_catalog")),
        (_guided_authority, ("_eligible_page_records", "_page_feature_resource_inputs")),
        (_guided_systems, ("ordinary_reconstruction_systems_service",)),
    )
)
_GUIDED_SYSTEMS_POLICY = vars(_guided_systems).get("ordinary_reconstruction_systems_service")
_GUIDED_AUTHORITY_TYPE = vars(_guided_authority).get("SourceAuthority")
_GUIDED_ELIGIBLE_PAGES = vars(_guided_authority).get("_eligible_page_records")
_GUIDED_PAGE_RESOURCE_INPUTS = vars(_guided_authority).get("_page_feature_resource_inputs")
_GUIDED_PAGE_MARKER_ISSUER = _capture_function_recipe(_guided_source_repair.page_feature_authorization_record)


def _qualified_guided_comparison(dependencies, service, provider, baseline, proposed, *, marker_issuer=None):
    # Only inspect the actual stock providers here. Eligibility should not
    # perform a second lookup through a configured runtime callback.
    return (type(dependencies) is CharacterUpdatePreviewRouteDependencies
            and provider is dependencies.ordinary_review_authority_provider
            and type(baseline) is _GUIDED_AUTHORITY_TYPE and type(proposed) is _GUIDED_AUTHORITY_TYPE
            and dependencies.prepare_native_derivation_foundation is prepare_native_derivation_foundation
            and dependencies.normalize_definition_with_prepared_native_foundation
                is normalize_definition_with_prepared_native_foundation
            and dependencies.prepare_character_update_adapters is prepare_character_update_adapters
            and dependencies.plan_character_update is plan_character_update
            and sys.modules is _GUIDED_REVIEW_MODULES
            and all(type(module) is ModuleType and _GUIDED_REVIEW_MODULES.get(module_name) is module
                    and all(_function_recipe_matches(recipe, vars(module).get(name)) for name, recipe in methods)
                    for module, module_name, methods in _GUIDED_REVIEW_PROJECTION)
            and _GUIDED_SYSTEMS_POLICY(service)
            and (marker_issuer is None or _function_recipe_matches(_GUIDED_PAGE_MARKER_ISSUER, marker_issuer)))


def _scoped_native_digest(plan, baseline, proposed, page_markers, *, candidate, page_records):
    """Compare the actual proposal and the stable inputs to newly issued markers."""
    page_inputs = _GUIDED_PAGE_RESOURCE_INPUTS(
        candidate, pages=_GUIDED_ELIGIBLE_PAGES(page_records), feature_statuses=proposed.statuses,
    )
    derived = plan.derived_character
    if page_markers:
        definition = dict(derived["definition"])
        source = dict(definition["source"])
        markers = list(source["source_authorizations"])
        for marker in page_markers:
            target = marker["target_id"]
            if markers.count(marker) != 1 or target not in page_inputs:
                raise ValueError("Reviewed page resource proof is unavailable.")
            comparison = {key: value for key, value in marker.items()
                          if key not in {"action_id", "operation_digest", "source_basis_digest", "source_snapshot_digest"}}
            markers[markers.index(marker)] = comparison
        source["source_authorizations"] = markers
        definition["source"] = source
        derived = {**derived, "definition": definition}
    return canonical_digest({
        "basis": "ordinary-guided-qualified-proposal-v2",
        "candidate_definition": plan.candidate_definition,
        "derived_character": derived,
        "page_resource_inputs": page_inputs,
        "baseline_qualification": baseline.guided_review_identity(),
        "candidate_qualification": proposed.guided_review_identity(page_markers),
    })


def _prepare_recompute(
    dependencies: CharacterUpdatePreviewRouteDependencies,
    *,
    campaign_slug: str,
    character_slug: str,
    record: object,
    foundation: _SourceFoundation,
    rows: Sequence[Mapping[str, str]],
) -> CharacterUpdateRecompute:
    choice_index = {choice.value: choice for choice in foundation.choices}
    intents = _intents_for_rows(rows, choice_index)
    operations = _normalized_operations(rows, choice_index)
    selected_choices = tuple(choice_index[str(row["choice"])] for row in rows)
    source_decisions = {
        (choice.source_kind, choice.source_value): SourceAccessDecision()
        for choice in foundation.choices
    }

    def resolve_access(source: SourceIdentity) -> SourceAccessDecision:
        try:
            kind = SourceKind(source.kind)
        except (TypeError, ValueError):
            return SourceAccessDecision(False, False, False)
        return source_decisions.get(
            (kind, str(source.value)),
            SourceAccessDecision(False, False, False),
        )

    page_records = list(foundation.campaign_page_records)

    def equipment_catalog(projected, *, campaign_page_records, **_unused):
        return _build_authoring_equipment_catalog(projected, foundation.systems_service, campaign_page_records)

    native_foundation = dependencies.prepare_native_derivation_foundation(
        record.definition,
        item_catalog={},
        spell_catalog=_build_scoped_spell_catalog(foundation.systems_service, campaign_slug),
        systems_service=foundation.systems_service,
        campaign_page_records=page_records,
    )

    from .character_source_authority import (
        build_reconciled_source_authority, numeric_target_values, source_authority_snapshot_digest,
    )
    from .committed_publication import active
    from .character_source_repair import (
        load_verified_manual_actions, load_verified_numeric_actions,
        page_feature_authorization_record, add_numeric_authorization,
    )
    from .character_update_planner import (
        CampaignEquipmentAdd, CampaignFeatureGrant, EquipmentSafeRelink,
        SystemsItemAdd,
    )
    from .committed_character_publication import config

    state = dict(record.state_record.state or {})
    revision = record.state_record.revision
    authority_state = state
    authority_revision = revision
    activated = active()
    manual_actions = load_verified_manual_actions(campaign_slug, character_slug) if activated else ()
    numeric_actions = load_verified_numeric_actions(campaign_slug, character_slug) if activated else ()
    reviewed_config_revision = config(campaign_slug)[0]["revision"] if activated else None
    pending_numeric_actions: list[dict[str, Any]] = []
    pending_markers: list[dict[str, Any]] = []

    def source_authority(definition: object, state_payload: Mapping[str, Any]):
        pending_options = ({"pending_page_feature_actions": tuple(pending_numeric_actions)}
                           if pending_numeric_actions else {})
        return build_reconciled_source_authority(
            definition=definition, state=dict(state_payload),
            state_revision=authority_revision,
            systems_service=foundation.systems_service,
            campaign_page_records=list(foundation.authority_page_records),
            verified_manual_actions=manual_actions,
            verified_numeric_actions=numeric_actions,
            **pending_options,
        )

    baseline_authority = source_authority(record.definition, state) if activated else None
    raw_numeric = numeric_target_values(record.definition, state) if activated else {}
    def unverified_target(key: tuple[str, str, str]) -> bool:
        if key[0] in {"field", "proficiency"}:
            return not baseline_authority.field_status(key[1]).is_effective
        if key[0] == "resource":
            kind, _, stable_id = key[1].partition(":")
            return not baseline_authority.resource_status(kind, stable_id).is_effective
        if key[0] == "spell_metric":
            _, family, row_id, metric = key[1].split(":", 3)
            return not baseline_authority.formula_metric_verified(family, row_id, metric)
        if key[0] == "spell_choice":
            return key[1].removeprefix("spell_choice:") not in baseline_authority.verified_spell_choices
        return True

    unverified_numeric = (
        {key: value for key, value in raw_numeric.items() if unverified_target(key)}
        if activated else {}
    )
    def normalize_for_publication(definition, authority):
        normalized = dependencies.normalize_definition_with_prepared_native_foundation(
            definition, native_foundation, source_authority=authority,
            mode="authoring" if activated else "historical",
            authoring_equipment_catalog=equipment_catalog,
        )
        if activated:
            # These values are recalculated from current authority on reads.
            # Preserve a retained value, but never publish the new projection.
            for field in ("native_choice_ledger", "native_grant_projection", "native_grant_diagnostics"):
                if field in definition.spellcasting:
                    normalized.spellcasting[field] = deepcopy(definition.spellcasting[field])
                else:
                    normalized.spellcasting.pop(field, None)
        return normalized

    # A relink cannot hide an unknown input by removing its old floor.
    baseline = normalize_for_publication(record.definition, baseline_authority)
    require_resolved_ability_inputs(baseline)

    def normalize_definition(payload: Mapping[str, Any]) -> Mapping[str, Any]:
        pending_numeric_actions.clear()
        pending_markers.clear()
        definition = dependencies.character_definition_from_dict(dict(payload))
        normalized = normalize_for_publication(
            definition, source_authority(definition, authority_state) if activated else None,
        )
        require_resolved_ability_inputs(normalized)
        if activated:
            final_values = numeric_target_values(normalized, state)
            if any(key not in final_values or final_values[key] != raw
                   for key, raw in unverified_numeric.items()):
                raise ValueError("Unverified historical numeric values need review before this update.")
            resource_grants = [
                (operation.payload, resource)
                for operation in prepared.operations
                if isinstance(operation.payload, CampaignFeatureGrant)
                for resource in operation.payload.resources
                if not any(str(row.get("id") or "").strip() == resource.resource_id
                           for row in list(record.definition.resource_templates or [])
                           if isinstance(row, dict))
            ]
            if resource_grants:
                basis_authority = source_authority(normalized, state)
                action_id = canonical_digest({
                    "character": character_slug,
                    "prior_definition": record.definition.to_dict(),
                    "prior_state": state, "state_revision": revision,
                    "operations": operations,
                    "source_snapshot": baseline_authority.source_snapshot_digest,
                    "config_revision": reviewed_config_revision,
                })
                marked_payload = dict(normalized.to_dict())
                for grant, resource in resource_grants:
                    templates = [row for row in normalized.resource_templates
                                 if isinstance(row, dict)
                                 and str(row.get("id") or "").strip() == resource.resource_id]
                    pages = [row for row in foundation.authority_page_records
                             if _page_ref(row) == grant.page_ref]
                    if len(templates) != 1 or len(pages) != 1:
                        raise ValueError("Current approved page resource proof is unavailable.")
                    page_revision = getattr(getattr(pages[0], "page", None),
                                            "committed_revision", None)
                    target = f"resource:{resource.resource_id}"
                    basis = basis_authority.resource_basis_digest(target)
                    if basis is None:
                        raise ValueError("Current approved page resource proof is unavailable.")
                    marker = page_feature_authorization_record(
                        definition=normalized, state=state, template=dict(templates[0]),
                        feature_id=grant.feature_id, page_ref=grant.page_ref,
                        page_revision=page_revision, source_basis_digest=basis,
                        source_snapshot_digest=baseline_authority.source_snapshot_digest,
                        operation_digest=action_id, config_revision=reviewed_config_revision,
                    )
                    marked_payload = add_numeric_authorization(marked_payload, marker)
                    pending_markers.append(marker)
                    pending_numeric_actions.append({"authorization": marker,
                                                    "source_basis_digest": basis})
                normalized = dependencies.character_definition_from_dict(marked_payload)
            # The owner-value map above is intentionally narrow. Compare the
            # stored definition itself with the exact bytes the planner would
            # publish, including nested numeric-bearing formulas and omissions.
            expected_rows = {
                "features": {op.payload.feature_id for op in prepared.operations
                             if isinstance(op.payload, CampaignFeatureGrant)},
                "equipment_catalog": {op.payload.equipment_id for op in prepared.operations
                                      if isinstance(op.payload,
                                                    (CampaignEquipmentAdd, SystemsItemAdd))},
                "resource_templates": {resource.resource_id
                                       for op in prepared.operations
                                       if isinstance(op.payload, CampaignFeatureGrant)
                                       for resource in op.payload.resources
                                       if any(marker.get("target_id") ==
                                              f"resource:{resource.resource_id}"
                                              for marker in pending_markers)},
            }
            ignored = frozenset({"source.source_authorizations"})
            raw_definition = record.definition.to_dict()
            final_definition = normalized.to_dict()
            # Inspect every historical number after removing only the source
            # fields newly attached by an exact, currently approved relink.
            numeric_comparison = deepcopy(final_definition)
            raw_equipment = list(raw_definition.get("equipment_catalog") or [])
            final_equipment = list(final_definition.get("equipment_catalog") or [])
            comparison_equipment = list(numeric_comparison.get("equipment_catalog") or [])
            for operation in prepared.operations:
                payload = operation.payload
                if not isinstance(payload, EquipmentSafeRelink):
                    continue
                equipment_id = payload.equipment_id
                if sum(getattr(op.payload, "equipment_id", None) == equipment_id
                       for op in prepared.operations) != 1:
                    continue
                old_rows = [row for row in raw_equipment if isinstance(row, Mapping)
                            and str(row.get("id") or "").strip() == equipment_id]
                new_rows = [row for row in final_equipment if isinstance(row, Mapping)
                            and str(row.get("id") or "").strip() == equipment_id]
                comparison_rows = [row for row in comparison_equipment
                                   if isinstance(row, Mapping)
                                   and str(row.get("id") or "").strip() == equipment_id]
                if (len(old_rows) != 1 or len(new_rows) != 1
                        or len(comparison_rows) != 1
                        or not payload.source.policy_allowed
                        or payload.source.ambiguous
                        or payload.source.choice_bearing):
                    continue
                old_row, new_row = old_rows[0], new_rows[0]
                if (old_row.get("page_ref") not in (None, "")
                        or old_row.get("systems_ref") not in (None, {})):
                    continue
                source_kind = SourceKind(payload.target_source.kind)
                if source_kind is SourceKind.CAMPAIGN_PAGE:
                    # A previous option, especially one containing a number,
                    # remains subject to the historical numeric guard.
                    if old_row.get("campaign_option") not in (None, {}):
                        continue
                    page_records = [row for row in foundation.campaign_page_records
                                    if _page_ref(row) == payload.target_source.value]
                    if len(page_records) != 1:
                        continue
                    page_record = page_records[0]
                    page = getattr(page_record, "page", None)
                    section = str(getattr(page, "section", "") or "").strip()
                    current_option = dict(
                        dependencies.build_campaign_page_character_option(
                            page_record,
                            default_kind="item" if section == "Items" else "feature",
                        ) or {}
                    ) or None
                    if (dependencies.campaign_option_is_choice_bearing(current_option or {})
                            or not dependencies.campaign_page_option_allowed(
                                page_record, field_kind="campaign_page_item",
                                campaign_option=current_option or {},
                            )
                            or payload.definition.get("campaign_option") != current_option):
                        continue
                    exempt_fields = ("page_ref", "campaign_option")
                elif source_kind is SourceKind.SYSTEMS_ENTRY:
                    entries = [entry for entry in foundation.systems_entries
                               if _entry_key(entry) == payload.target_source.value]
                    if len(entries) != 1 or str(getattr(entries[0], "entry_type", "") or "").strip().casefold() != "item":
                        continue
                    exempt_fields = ("systems_ref",)
                else:
                    continue
                expected_option = payload.definition.get("campaign_option")
                if (not _safe_relink_definition_change(
                        old_row, payload.definition, payload.target_source,
                        has_campaign_option_expectation=source_kind is SourceKind.CAMPAIGN_PAGE,
                        expected_campaign_option=expected_option,
                    ) or not _safe_relink_definition_change(
                        old_row, new_row, payload.target_source,
                        has_campaign_option_expectation=source_kind is SourceKind.CAMPAIGN_PAGE,
                        expected_campaign_option=expected_option,
                    ) or any(new_row.get(field) != payload.definition.get(field)
                             for field in exempt_fields)):
                    continue
                comparison_row = comparison_rows[0]
                for field in exempt_fields:
                    if field in old_row:
                        comparison_row[field] = deepcopy(old_row[field])
                    else:
                        comparison_row.pop(field, None)
            deltas = historical_numeric_delta_paths(
                raw_definition, numeric_comparison,
                expected_new_rows=expected_rows, ignored_paths=ignored,
            )
            baseline_deltas = set(historical_numeric_delta_paths(
                raw_definition, baseline.to_dict(), ignored_paths=ignored,
            ))
            if deltas:
                projection = prepared.project_semantics(
                    raw_definition,
                    {"definition": final_definition, "state": state}, state,
                )
                if projection.warnings:
                    raise ValueError("Historical numeric review projection is ambiguous.")
                disclosed = {(SemanticCategory(row.category), row.identity)
                             for row in projection.rows}
                source_change = any(
                    isinstance(op.payload, (CampaignFeatureGrant,
                                            CampaignEquipmentAdd, SystemsItemAdd,
                                            EquipmentSafeRelink))
                    and op.payload.source.policy_allowed
                    and not op.payload.source.ambiguous
                    and not op.payload.source.choice_bearing
                    for op in prepared.operations
                )
                final_authority = source_authority(normalized, state)
                attacks = {_attack_identity(row): row
                           for row in normalized.attacks or []
                           if isinstance(row, dict)}
                for path in deltas:
                    if path in baseline_deltas or not source_change:
                        raise ValueError("Historical numeric values need review before this update.")
                    if path == "stats.armor_class":
                        allowed = (
                            (SemanticCategory.ARMOR_CLASS, "armor-class") in disclosed
                            and final_authority.field_status("stats.armor_class").is_effective
                        )
                    elif path.startswith("attacks["):
                        attack_id = path.removeprefix("attacks[").split("]", 1)[0]
                        attack = attacks.get(attack_id)
                        allowed = (
                            attack is not None
                            and (SemanticCategory.ATTACKS, attack_id) in disclosed
                            and final_authority.attack_inputs_effective(attack, normalized)
                        )
                    else:
                        allowed = False
                    if not allowed:
                        raise ValueError("Historical numeric values need review before this update.")
        return dict(normalized.to_dict())

    def merge_state(
        definition_payload: Mapping[str, Any],
        state_payload: Mapping[str, Any],
    ) -> Mapping[str, Any]:
        definition = dependencies.character_definition_from_dict(
            dict(definition_payload)
        )
        return dict(
            dependencies.merge_state_with_definition(
                definition,
                dict(state_payload),
                source_authority=(source_authority(definition, state_payload)
                                  if activated else None),
            )
        )

    prepared = dependencies.prepare_character_update_adapters(
        target_identity=f"{campaign_slug}/{character_slug}",
        baseline_identity=(
            "character-state-revision-"
            f"{int(getattr(getattr(record, 'state_record', None), 'revision', 0))}"
        ),
        definition=dict(record.definition.to_dict()),
        state=dict(record.state_record.state or {}),
        intents=intents,
        campaign_page_records=foundation.campaign_page_records,
        systems_entries=foundation.systems_entries,
        resolve_access=resolve_access,
        normalize_definition=normalize_definition,
        merge_state=merge_state,
    )
    plan = dependencies.plan_character_update(
        prepared.snapshot,
        prepared.operations,
        **prepared.planner_kwargs(),
    )

    def readback_semantic_rows(readback_record: object) -> Sequence[object]:
        nonlocal authority_state, authority_revision
        prior_state, prior_revision = authority_state, authority_revision
        authority_state = dict(readback_record.state_record.state or {})
        authority_revision = readback_record.state_record.revision
        try:
            derived = prepared.derive(
                dict(readback_record.definition.to_dict()), authority_state,
            )
        finally:
            authority_state, authority_revision = prior_state, prior_revision
        if tuple(getattr(derived, "warnings", ())):
            raise ValueError("Character update readback derivation returned warnings.")
        projection = prepared.project_semantics(
            dict(prepared.snapshot.definition),
            dict(derived.character),
            dict(prepared.snapshot.state or {}),
        )
        if tuple(getattr(projection, "warnings", ())):
            raise ValueError("Character update readback projection returned warnings.")
        return tuple(projection.rows)

    scoped_config_revision = None
    native_digest = None
    reviewed_authority = None
    def refresh_review_basis() -> tuple[str, str]:
        context = dependencies.load_character_apply_context(
            campaign_slug, character_slug,
        )
        if context is None:
            raise ValueError("Reviewed Character source is unavailable.")
        current_campaign, _ = context
        current_foundation = _build_source_foundation(
            dependencies, campaign_slug, current_campaign, record, operations=operations,
        )
        try:
            current_rows = _rows_for_normalized_operations(operations, current_foundation.choices)
        except CharacterUpdateStaleError as exc:
            raise CharacterStateConflictError("Reviewed Character policy changed before publication.") from exc
        current_choices = {choice.value: choice for choice in current_foundation.choices}
        current_selection = tuple(current_choices[row["choice"]] for row in current_rows)
        # The publisher still compares the full current authority within Apply.
        snapshot_digest = source_authority_snapshot_digest(
            campaign_slug, current_foundation.systems_service,
            list(current_foundation.authority_page_records),
        )
        if scoped_config_revision is not None and (
                snapshot_digest != baseline_authority.source_snapshot_digest
                or config(campaign_slug)[0]["revision"] != scoped_config_revision):
            raise CharacterStateConflictError("Reviewed Character source changed during Apply.")
        return (
            _source_digest(current_foundation, current_selection, snapshot_digest,
                           scoped_config_revision=scoped_config_revision),
            _policy_digest(current_selection),
        )
    if activated and isinstance(getattr(plan, "candidate_definition", None), Mapping):
        derived = getattr(plan, "derived_character", None)
        candidate_payload = (derived.get("definition") if isinstance(derived, Mapping)
                             else None)
        if not isinstance(candidate_payload, Mapping):
            raise ValueError("Reviewed Character candidate is unavailable.")
        candidate_definition = dependencies.character_definition_from_dict(
            dict(candidate_payload)
        )
        coordinator = current_app.extensions["character_publication_coordinator"]
        provider = coordinator.numeric_authority_provider
        if not callable(provider):
            raise ValueError("Reviewed Character source authority is unavailable.")
        prospective_state = (derived.get("state")
                             if StateImpact(plan.state_impact) is StateImpact.RECONCILE_REQUIRED else state)
        if not isinstance(prospective_state, Mapping):
            raise ValueError("Reviewed Character state is unavailable.")
        reviewed_authority = provider(record, candidate_definition, dict(prospective_state))
        if pending_markers:
            from .character_source_authority import with_pending_page_feature_witnesses
            reviewed_authority = with_pending_page_feature_witnesses(
                reviewed_authority, candidate_definition, state, tuple(pending_markers),
            )
        if reviewed_authority is None:
            raise ValueError("Reviewed Character source authority is unavailable.")
        if reviewed_authority.source_snapshot_digest != baseline_authority.source_snapshot_digest:
            raise ValueError("Character source changed during update review.")
        if config(campaign_slug)[0]["revision"] != reviewed_config_revision:
            raise ValueError("Character source changed during update review.")
        if _qualified_guided_comparison(dependencies, foundation.systems_service,
                                        provider, baseline_authority, reviewed_authority,
                                        marker_issuer=page_feature_authorization_record if pending_markers else None):
            scoped_config_revision = reviewed_config_revision
            native_digest = _scoped_native_digest(
                plan, baseline_authority, reviewed_authority, tuple(pending_markers),
                candidate=candidate_definition, page_records=foundation.authority_page_records,
            )
    if native_digest is None:
        native_digest = canonical_digest({
            "candidate_definition": getattr(plan, "candidate_definition", None),
            "derived_character": getattr(plan, "derived_character", None),
        })
    return CharacterUpdateRecompute(
        record=record,
        plan=plan,
        operations=operations,
        source_digest=_source_digest(
            foundation, selected_choices, baseline_authority.source_snapshot_digest if activated else "closed",
            scoped_config_revision=scoped_config_revision,
        ),
        policy_digest=_policy_digest(selected_choices),
        native_digest=native_digest,
        readback_semantic_rows=readback_semantic_rows,
        reviewed_authority=reviewed_authority,
        reviewed_config_revision=reviewed_config_revision,
        pending_page_feature_markers=tuple(pending_markers),
        refresh_review_basis=refresh_review_basis if activated else None,
    )


def _project_plan(plan: object) -> dict[str, object]:
    operations = [
        {
            "number": index + 1,
            "label": _OPERATION_LABELS.get(
                OperationKind(operation.kind), "Character update operation"
            ),
            "status": str(getattr(operation.status, "value", operation.status)).replace(
                "_", " "
            ).title(),
        }
        for index, operation in enumerate(tuple(getattr(plan, "operations", ())))
    ]
    diagnostics = [
        {
            "message": _DIAGNOSTIC_MESSAGES.get(
                diagnostic.code,
                "The preview found an unsupported conflict.",
            )
        }
        for diagnostic in tuple(getattr(plan, "diagnostics", ()))
    ]

    reconciliation = getattr(plan, "reconciliation", None)
    inventory_additions = dict(getattr(reconciliation, "inventory", ()))
    semantic_rows = tuple(getattr(plan, "semantic_diff", ()))
    categories: list[dict[str, object]] = []
    for category in SemanticCategory:
        rows_by_change: dict[ChangeKind, list[dict[str, object]]] = {
            change: [] for change in ChangeKind
        }
        for row in semantic_rows:
            if SemanticCategory(row.category) is not category:
                continue
            change = ChangeKind(row.change)
            quantity = (
                inventory_additions.get(row.identity)
                if category is SemanticCategory.EQUIPMENT_INVENTORY and change is ChangeKind.ADDED
                else None
            )
            rows_by_change[change].append(
                {
                    "label": str(row.label),
                    "before": str(row.before),
                    "after": str(row.after),
                    "quantity": quantity,
                }
            )
        categories.append(
            {
                "key": category.value,
                "label": category.value[0].upper() + category.value[1:],
                "groups": [
                    {
                        "key": change.value,
                        "label": change.value.title(),
                        "rows": rows_by_change[change],
                    }
                    for change in ChangeKind
                ],
                "has_changes": any(rows_by_change.values()),
            }
        )

    status = PlanStatus(getattr(plan, "status"))
    state_impact = StateImpact(getattr(plan, "state_impact"))
    return {
        "status": status.value,
        "status_label": _PLAN_STATUS_LABELS[status],
        "state_impact": state_impact.value,
        "state_impact_label": _STATE_IMPACT_LABELS[state_impact],
        "resource_addition_count": len(
            tuple(getattr(reconciliation, "resources", ()))
        ),
        "inventory_addition_count": len(
            tuple(getattr(reconciliation, "inventory", ()))
        ),
        "operations": operations,
        "diagnostics": diagnostics,
        "categories": categories,
    }


def _fault_review() -> dict[str, object]:
    return {
        "status": "fault",
        "status_label": "Preview needs inspection",
        "state_impact": "unknown",
        "state_impact_label": (
            "No update was applied. Refresh the character, inspect the selected "
            "sources, and return to this preview."
        ),
        "resource_addition_count": 0,
        "inventory_addition_count": 0,
        "operations": [],
        "diagnostics": [
            {
                "message": (
                    "The current character or source foundation could not be "
                    "prepared safely."
                )
            }
        ],
        "categories": [
            {
                "key": category.value,
                "label": category.value[0].upper() + category.value[1:],
                "groups": [],
                "has_changes": False,
            }
            for category in SemanticCategory
        ],
    }


def _receipt_state_handling(
    classification: CharacterUpdateApplyClassification,
    state_impact: str,
) -> str:
    if classification is CharacterUpdateApplyClassification.CONFIRMED_APPLIED:
        if state_impact == StateImpact.RECONCILE_REQUIRED.value:
            return "Only the reviewed resource or inventory state was reconciled."
        return "Existing Character state was preserved exactly."
    if classification is CharacterUpdateApplyClassification.UNCHANGED:
        return "No Character definition or state change was needed."
    if classification is CharacterUpdateApplyClassification.UNCERTAIN:
        if state_impact == StateImpact.RECONCILE_REQUIRED.value:
            return (
                "The review expected only the reviewed resource or inventory state "
                "to be reconciled; the current result is unconfirmed."
            )
        return (
            "The review expected existing Character state to remain exact; the "
            "current result is unconfirmed."
        )
    return "No reviewed Character state change was intentionally applied."


def _outcome_receipt(
    classification: CharacterUpdateApplyClassification,
    review: Mapping[str, object] | None,
) -> tuple[dict[str, object], int]:
    presentation = _OUTCOME_PRESENTATION[classification]
    captured = dict(review or {})
    operations = list(captured.get("operations") or [])
    state_impact = str(captured.get("state_impact") or "")
    receipt = {
        "heading": presentation["heading"],
        "message": presentation["message"],
        "scope_heading": presentation["scope_heading"],
        "tone": presentation["tone"],
        "operation_count": len(operations) if review is not None else None,
        "state_handling": (
            _receipt_state_handling(classification, state_impact)
            if review is not None
            else None
        ),
        "categories": list(captured.get("categories") or []),
        "uncertain": classification is CharacterUpdateApplyClassification.UNCERTAIN,
    }
    return receipt, int(presentation["status_code"])


def _render_page(
    *,
    campaign: object,
    record: object,
    choices: Sequence[_UpdateChoice],
    operation_count: str,
    rows: Sequence[Mapping[str, str]],
    errors: Mapping[str, str] | None = None,
    first_error: str | None = None,
    review: Mapping[str, object] | None = None,
    apply_result: Mapping[str, object] | None = None,
    focus_added_change: bool = False,
    preview_only: bool = False,
    status_code: int = 200,
):
    return (
        render_template(
            "character_update_preview.html",
            campaign=campaign,
            character=getattr(record, "definition", None),
            choice_groups=_choice_groups(choices),
            choice_count=len(choices),
            operation_count=operation_count,
            operation_rows=list(rows),
            operation_limit=MAX_OPERATIONS,
            errors=dict(errors or {}),
            first_error=first_error,
            focus_added_change=focus_added_change,
            review=dict(review or {}) if review is not None else None,
            apply_result=(
                dict(apply_result or {}) if apply_result is not None else None
            ),
            preview_only=preview_only,
            active_nav="characters",
        ),
        status_code,
    )


def register_character_update_preview_route(
    app: Any,
    *,
    dependencies: CharacterUpdatePreviewRouteDependencies,
) -> None:
    def character_update_preview_view(
        campaign_slug: str,
        character_slug: str,
    ):
        actor = dependencies.get_authenticated_user()
        preview_only = bool(
            request.method == "GET"
            and dependencies.get_current_auth_source() == "view_as"
            and actor is not None
            and bool(getattr(actor, "is_admin", False))
        )
        can_manage = bool(dependencies.can_manage_campaign_session(campaign_slug))
        if not can_manage and not preview_only:
            abort(403)
        if request.args.get("mode") == "reconstruction" or request.form.get("mode") == "reconstruction":
            from .character_reconstruction_routes import reconstruction_view
            return reconstruction_view(dependencies, campaign_slug, character_slug,
                                       preview_only=preview_only)

        if request.method == "POST":
            intent = _single_value("intent")
            if intent not in _POST_INTENTS:
                abort(400)
            if intent == _INTENT_APPLY:
                if not _has_only_apply_form_fields():
                    abort(400)
            elif not _has_only_structural_form_fields():
                abort(400)
            if intent == _INTENT_CANCEL:
                return redirect(
                    url_for(
                        "character_read_view",
                        campaign_slug=campaign_slug,
                        character_slug=character_slug,
                    )
                )
        else:
            intent = None

        if intent == _INTENT_APPLY:
            actor_user_id = getattr(actor, "id", None)
            review_token = _single_value("review_token")
            if (
                isinstance(actor_user_id, bool)
                or not isinstance(actor_user_id, int)
                or actor_user_id < 1
                or review_token is None
            ):
                abort(400)
            loaded_context: list[tuple[object, object]] = []
            captured_apply_review: list[dict[str, object]] = []

            def recompute(
                operations: tuple[Mapping[str, Any], ...],
            ) -> CharacterUpdateRecompute:
                context = dependencies.load_character_apply_context(
                    campaign_slug,
                    character_slug,
                )
                if context is None:
                    raise CharacterUpdateStaleError(
                        "Character update target is incomplete or protected."
                    )
                campaign, record = context
                loaded_context[:] = [(campaign, record)]
                if len(operations) == 1 and operations[0].get("kind") == "native_language_elective_decision":
                    from .character_reconstruction_routes import prepare_language_elective_review
                    from .character_source_repair import SourceRepairError
                    try:
                        result = prepare_language_elective_review(dependencies, campaign, record,
                            dict(operations[0]), actor_user_id)
                    except (SourceRepairError, ValueError) as exc:
                        raise CharacterUpdateStaleError(str(exc)) from exc
                    captured_apply_review[:] = [_project_plan(result.plan)]
                    return result
                if len(operations) == 1 and operations[0].get("kind") == "native_reconstruction":
                    from .character_reconstruction_routes import prepare_reconstruction_review
                    from .character_source_repair import SourceRepairError
                    try:
                        result = prepare_reconstruction_review(dependencies, campaign, record,
                            dict(operations[0]["inputs"]), actor_user_id)
                    except (SourceRepairError, ValueError) as exc:
                        raise CharacterUpdateStaleError(str(exc)) from exc
                    captured_apply_review[:] = [_project_plan(result.plan)]
                    return result
                if not (
                    dependencies.is_dnd_5e_system(getattr(campaign, "system", ""))
                    and dependencies.is_dnd_5e_system(
                        getattr(getattr(record, "definition", None), "system", "")
                    )
                ):
                    raise CharacterUpdateStaleError(
                        "Character update target is unsupported."
                    )
                foundation = _build_source_foundation(
                    dependencies,
                    campaign_slug,
                    campaign,
                    record,
                    operations=operations,
                )
                rows = _rows_for_normalized_operations(
                    operations,
                    foundation.choices,
                )
                recompute_value = _prepare_recompute(
                    dependencies,
                    campaign_slug=campaign_slug,
                    character_slug=character_slug,
                    record=record,
                    foundation=foundation,
                    rows=rows,
                )
                captured_apply_review[:] = [_project_plan(recompute_value.plan)]
                return recompute_value

            result = dependencies.character_update_apply_engine.apply(
                review_token,
                actor_user_id=actor_user_id,
                campaign_slug=campaign_slug,
                character_slug=character_slug,
                recompute=recompute,
            )
            if loaded_context:
                campaign, record = loaded_context[0]
            else:
                context = dependencies.load_character_apply_context(
                    campaign_slug,
                    character_slug,
                )
                if context is None:
                    abort(404)
                campaign, record = context
            receipt, status_code = _outcome_receipt(
                result.classification,
                captured_apply_review[0] if captured_apply_review else None,
            )
            return _render_page(
                campaign=campaign,
                record=record,
                choices=(),
                operation_count="1",
                rows=(),
                apply_result=receipt,
                status_code=status_code,
            )

        campaign, record = dependencies.load_character_context(
            campaign_slug, character_slug
        )
        if not (
            dependencies.is_dnd_5e_system(getattr(campaign, "system", ""))
            and dependencies.is_dnd_5e_system(
                getattr(getattr(record, "definition", None), "system", "")
            )
        ):
            return dependencies.redirect_unsupported_native_character_tools(
                campaign_slug,
                character_slug=character_slug,
                message="Character update preview is available only for DND-5E characters.",
            )

        if request.method == "POST":
            require_complete = intent == _INTENT_REVIEW
            operation_count, rows, errors, first_error = _parse_form(
                None,
                require_complete=require_complete,
            )
            if intent == _INTENT_REMOVE_LAST and "operation-count" not in errors:
                if len(rows) == 1:
                    errors["operation-count"] = "Keep at least one change in the update."
                    first_error = "operation-count"
                else:
                    removed_index = rows.pop()["index"]
                    errors.pop(f"operation-{removed_index}-choice", None)
                    errors.pop(f"operation-{removed_index}-quantity", None)
                    first_error = next(iter(errors), None)
                    operation_count = str(len(rows))
        else:
            require_complete = False
            operation_count = "1"
            rows = _empty_rows(1)
            errors = {}
            first_error = None

        def load_foundation(submitted_choices: frozenset[str] | None = None) -> _SourceFoundation:
            return _build_source_foundation(
                dependencies, campaign_slug, campaign, record, submitted_choices=submitted_choices,
            )

        submitted_choices = (
            frozenset(row["choice"] for row in rows)
            if require_complete and not errors else None
        )
        foundation = load_foundation(submitted_choices)
        if request.method == "GET":
            return _render_page(
                campaign=campaign,
                record=record,
                choices=foundation.choices,
                operation_count=operation_count,
                rows=rows,
                preview_only=preview_only,
            )

        original_rows, original_errors, original_first_error = rows, errors, first_error

        def validate_choices(candidate: _SourceFoundation):
            return _validate_row_choices(
                original_rows, {choice.value: choice for choice in candidate.choices},
                original_errors, original_first_error, require_complete=require_complete,
            )

        rows, errors, first_error = validate_choices(foundation)
        if submitted_choices is not None and errors:
            foundation = load_foundation()
            rows, errors, first_error = validate_choices(foundation)
        focus_added_change = False
        if intent == _INTENT_ADD_CHANGE and not errors:
            if len(rows) == MAX_OPERATIONS:
                errors["operation-count"] = f"An update can contain up to {MAX_OPERATIONS} changes."
                first_error = "operation-count"
            else:
                rows.append({"index": str(len(rows)), "choice": "", "quantity": "1"})
                operation_count = str(len(rows))
                focus_added_change = True
        if errors or intent in _DRAFT_INTENTS:
            return _render_page(
                campaign=campaign,
                record=record,
                choices=foundation.choices,
                operation_count=operation_count,
                rows=rows,
                errors=errors,
                first_error=first_error,
                focus_added_change=focus_added_change,
                status_code=400 if errors else 200,
            )

        try:
            recompute_value = _prepare_recompute(
                dependencies,
                campaign_slug=campaign_slug,
                character_slug=character_slug,
                record=record,
                foundation=foundation,
                rows=rows,
            )
            plan = recompute_value.plan
            review = _project_plan(plan)
            if PlanStatus(plan.status) is PlanStatus.NO_OP:
                receipt, status_code = _outcome_receipt(
                    CharacterUpdateApplyClassification.UNCHANGED,
                    review,
                )
                return _render_page(
                    campaign=campaign,
                    record=record,
                    choices=(),
                    operation_count=operation_count,
                    rows=(),
                    apply_result=receipt,
                    status_code=status_code,
                )
            actor_user_id = getattr(actor, "id", None)
            if (
                PlanStatus(plan.status) is PlanStatus.READY
                and isinstance(actor_user_id, int)
                and not isinstance(actor_user_id, bool)
            ):
                issue = dependencies.character_update_apply_engine.issue_review(
                    recompute_value,
                    actor_user_id=actor_user_id,
                )
                review["review_token"] = issue.token
                review["apply_available"] = bool(issue.token)
            else:
                review["review_token"] = None
                review["apply_available"] = False
            status_code = 200
        except (AbilityInputRecoveryRequired, ActivationPrerequisiteError) as exc:
            if submitted_choices is not None:
                foundation = load_foundation()
            return _render_page(
                campaign=campaign, record=record, choices=foundation.choices,
                operation_count=operation_count, rows=rows,
                errors={"operation-0-choice": str(exc)},
                first_error="operation-0-choice", status_code=400,
            )
        except Exception:
            review = _fault_review()
            status_code = 409

        return _render_page(
            campaign=campaign,
            record=record,
            choices=foundation.choices,
            operation_count=operation_count,
            rows=rows,
            review=review,
            status_code=status_code,
        )

    app.add_url_rule(
        "/campaigns/<campaign_slug>/characters/<character_slug>/update-preview",
        endpoint="character_update_preview_view",
        view_func=campaign_scope_access_required("characters")(
            character_update_preview_view
        ),
        methods=("GET", "POST"),
    )

    from .character_source_repair_routes import register_character_source_repair_route
    register_character_source_repair_route(app, dependencies=dependencies)


__all__ = [
    "CharacterUpdatePreviewRouteDependencies",
    "register_character_update_preview_route",
]
