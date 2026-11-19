"""Closed remaining-count plans and identity-bound native display overlays.

Only worker preparation qualifies owners. Consumers inspect plain signed
constraints and actual counters; they never reconstruct source authority.
"""
from __future__ import annotations

from .character_presenter import summarize_resource_value, summarize_linked_resource
from .prepared_counter_capability import is_independent_remaining_counter


def checked_rows(state, plan):
    """Validate every admitted current counter and its unchanged selector."""
    if type(plan) is not list or len(plan) > 64:
        raise ValueError("Unsupported resource plan")
    rows = state.get("resources", [])
    if type(rows) is not list:
        raise ValueError("Unsupported resources")
    result, indices = {}, set()
    for entry in plan:
        if (type(entry) is not dict or set(entry) != {"index", "id", "max"}
                or type(entry["index"]) is not int or not 0 <= entry["index"] < len(rows)
                or entry["index"] in indices or type(entry["id"]) is not str
                or not entry["id"] or entry["id"] != entry["id"].strip()
                or entry["id"] in result or type(entry["max"]) is not int or entry["max"] < 0):
            raise ValueError("Unsupported resource plan")
        row = rows[entry["index"]]
        if (type(row) is not dict or row.get("id") != entry["id"]
                or sum(type(other) is dict and other.get("id") == entry["id"] for other in rows) != 1
                or type(row.get("max")) is not int or row["max"] != entry["max"]
                or type(row.get("current")) is not int or not 0 <= row["current"] <= entry["max"]):
            raise ValueError("Planned resource state changed")
        indices.add(entry["index"])
        result[entry["id"]] = row
    return result


def _current_source_declares_counter(feature, systems_service, pages):
    """Read an execution hint from current source, never copied mechanics.

    These reads belong to the compiler's ordinary phase/readset. The caller
    independently proves the feature, physical owner and evaluated capacity.
    """
    from .character_source_authority import _source_identity, _current_systems_entry

    source_kind, source_key = _source_identity(feature)
    if source_kind in {"systems", "systems_slug"}:
        entry = _current_systems_entry(
            systems_service.source_read_phase.owner.campaign_slug,
            source_kind, source_key, systems_service,
        )
        metadata = entry.metadata if entry is not None else None
    elif source_kind == "page":
        records = pages.get(source_key, [])
        metadata = records[0].metadata if len(records) == 1 else None
    else:
        return False
    return (type(metadata) is dict
            and is_independent_remaining_counter(metadata.get("counter_capability")))


def _simple_page_counter(option, source_metadata):
    """Only the existing single-resource grammar, with no other mechanics.

    In particular, a hint cannot introduce ability/sum formulas, choices,
    state gates or compound effects that the page tracker does not implement.
    """
    from .prepared_character_live import _same

    raw = source_metadata.get("character_option") if type(source_metadata) is dict else None
    if (type(raw) is not dict
            or not raw.keys() <= {"kind", "name", "description", "description_markdown",
                                  "activation_type", "resource", "overlay_support"}
            or raw.get("kind", "feature") != "feature"):
        return False
    fields = {"kind", "page_ref", "title", "summary", "display_name", "feature_name",
              "description_markdown", "activation_type", "proficiencies",
              "stat_adjustments", "spells", "resource", "mechanic_effects",
              "modeled_effects", "overlay_support"}
    if (type(option) is not dict or not option.keys() <= fields
            or option.get("kind") != "feature"
            or option.get("stat_adjustments") or option.get("spells")
            or option.get("modeled_effects")):
        return False
    proficiencies = option.get("proficiencies", {})
    if type(proficiencies) is not dict or any(proficiencies.values()):
        return False
    resource = option.get("resource")
    if (type(resource) is not dict
            or not _same(raw.get("resource"), resource)
            or not resource.keys() <= {"label", "max", "scaling", "reset_on"}
            or type(resource.get("label")) is not str
            or resource.get("reset_on") not in {"manual", "short_rest", "long_rest"}
            or ("max" in resource and (type(resource["max"]) is not int or resource["max"] <= 0))):
        return False
    scaling = resource.get("scaling")
    if scaling is not None:
        if (type(scaling) is not dict
                or not scaling.keys() <= {"mode", "minimum", "maximum", "round", "thresholds"}
                or scaling.get("mode") not in {"level", "half_level", "proficiency_bonus", "thresholds"}
                or any(type(scaling[key]) is not int or scaling[key] < 0
                       for key in ("minimum", "maximum") if key in scaling)
                or ("round" in scaling and scaling["round"] not in {"down", "up", "nearest"})):
            return False
        thresholds = scaling.get("thresholds")
        if scaling["mode"] == "thresholds":
            if (type(thresholds) is not list or not 1 <= len(thresholds) <= 64
                    or any(type(row) is not dict or set(row) != {"level", "value"}
                           or any(type(row[key]) is not int or row[key] <= 0
                                  for key in ("level", "value")) for row in thresholds)):
                return False
        elif thresholds is not None:
            return False
    elif "max" not in resource:
        return False
    effects = option.get("mechanic_effects", [])
    return (type(effects) is list and len(effects) <= 1
            and all(type(row) is dict and set(row) == {"kind", "resource", "source"}
                    and row["kind"] == "resource_template" and row["resource"] == resource
                    and row["source"] == "character_option.resource" for row in effects))


def _dependent_resource_ids(authority):
    """Keep native current-dependent providers outside the independent mask.

    The qualified slot-provider contract already declares resource inputs even
    before a temporary slot exists. Their other presentation/action fields are
    not counter DTO bindings, so they must follow native invalidation for now.
    Unknown dependency shapes decline the plan rather than mean no consumers.
    """
    import json
    from .character_spell_slots import _grant_context

    try:
        context = _grant_context(authority)
    except (TypeError, json.JSONDecodeError):
        return None
    if type(context) is not dict or type(context.get("providers")) is not list:
        return None
    result = set()
    for provider in context["providers"]:
        dependencies = provider.get("required_resources") if type(provider) is dict else None
        if type(dependencies) is not list:
            return None
        for path in dependencies:
            if type(path) is not str or ":" not in path:
                return None
            kind, identifier = path.split(":", 1)
            if not kind or not identifier or path != path.strip():
                return None
            if kind == "resource":
                result.add(identifier)
    return result


def build_plan(definition, state, authority, *, systems_service=None, campaign_page_records=None):
    """Select current-source-declared counters under owned worker proof.

    Registry rules still derive managed ownership/capacity, but registry-only
    opt-ins and saved declarations never grant the live-current exemption.
    """
    from flask import has_request_context
    from .character_models import CharacterDefinition
    from .character_source_authority import (
        SourceAuthority, _current_managed_pool_owners, _eligible_page_records,
        _page_feature_resource_bases, _source_identity,
    )
    from .campaign_page_store import CampaignPageRecord
    from .models import Page
    from .systems_service import PhaseCharacterReadSystemsService
    from .managed_resource_registry import (
        managed_resource_feature_identity, resolve_managed_resource_family_and_member,
    )
    from .character_tracker_associations import physical_id

    if (has_request_context() or type(definition) is not CharacterDefinition
            or type(authority) is not SourceAuthority
            or type(systems_service) is not PhaseCharacterReadSystemsService
            or type(state) is not dict):
        return []
    phase = systems_service.source_read_phase
    if phase is None:
        return []
    phase.require_open()
    if (phase.systems_view() is not systems_service
            or phase.owner.campaign_slug != definition.campaign_slug
            or phase.owner.character_slug != definition.character_slug):
        return []
    records = [] if campaign_page_records is None else campaign_page_records
    if (type(records) not in (list, tuple)
            or any(type(record) is not CampaignPageRecord or type(record.page) is not Page
                   or type(record.metadata) is not dict
                   or record.campaign_slug != definition.campaign_slug for record in records)):
        return []
    if any(not phase._page_record_matches(record) for record in records):
        return []
    pages = _eligible_page_records(records)
    dependent_resources = _dependent_resource_ids(authority)
    if dependent_resources is None:
        return []
    features = definition.features
    resources = state.get("resources", [])
    result = []
    pools = None
    page_bases = None
    if (type(features) is not list or any(type(feature) is not dict for feature in features)
            or type(definition.resource_templates) is not list or type(resources) is not list):
        return result
    for feature in features:
        feature_id = feature.get("id")
        tracker = feature.get("tracker_ref")
        if (type(feature_id) is not str or not feature_id
                or sum(row.get("id") == feature_id for row in features) != 1
                or authority.status_for("feature", feature_id) != "VERIFIED"
                or type(tracker) is not str or not tracker or tracker != tracker.strip()
                or tracker in dependent_resources):
            continue
        owners = [row for row in features if str(row.get("tracker_ref") or "").strip() == tracker]
        templates = [row for row in definition.resource_templates
                     if type(row) is dict and row.get("id") == tracker]
        observed = [(index, row) for index, row in enumerate(resources)
                    if type(row) is dict and row.get("id") == tracker]
        if owners != [feature] or len(templates) != 1 or len(observed) != 1:
            continue
        status = authority.resource_status("resource", tracker)
        if (not status.is_effective or type(status.effective) is not dict
                or type(status.raw) is not dict or status.effective.get("id") != tracker
                or type(status.effective.get("max")) is not int
                or type(status.raw.get("max")) is not int
                or status.raw["max"] != status.effective["max"]):
            continue
        source_kind, source_key = _source_identity(feature)
        if (source_kind == "page"
                and tracker == "campaign-option-tracker:" + feature_id):
            sources = pages.get(source_key, [])
            source_metadata = sources[0].metadata if len(sources) == 1 else None
            if (status.status != "VERIFIED" or status.reason != ""
                    or type(templates[0].get("display_order", 0)) is not int
                    or not _simple_page_counter(feature.get("campaign_option"), source_metadata)
                    or not _current_source_declares_counter(feature, systems_service, pages)):
                continue
            if page_bases is None:
                page_bases = _page_feature_resource_bases(
                    definition, pages=pages, feature_statuses=authority.statuses,
                    source_snapshot_digest=authority.source_snapshot_digest,
                )
            key = "resource:" + tracker
            bound_bases = [value for name, value in authority.resource_basis_digests if name == key]
            if (key not in page_bases or len(bound_bases) != 1 or not bound_bases[0]
                    or bound_bases[0] != page_bases[key]
                    or status.raw != templates[0] or status.effective != templates[0]):
                continue
            index, _row = observed[0]
            entry = {"index": index, "id": tracker, "max": status.effective["max"]}
            try:
                checked_rows(state, [entry])
            except ValueError:
                continue
            result.append(entry)
            continue
        family, member = resolve_managed_resource_family_and_member(feature)
        identity = managed_resource_feature_identity(feature)
        canonical = feature
        if identity is None and systems_service is not None:
            # A historical display citation is not a canonical source identity.
            # Reuse the native current-source proof, not a source string guessed
            # from the row's reference. Only the worker passes this live reader.
            if pools is None:
                pools = _current_managed_pool_owners(
                    definition, systems_service=systems_service,
                    pages=pages,
                    verified_class_rows=authority.verified_class_rows,
                    feature_statuses=authority.statuses,
                    feature_composition=authority.feature_composition,
                    tracker_bindings=authority.tracker_associations,
                )
            pool = pools.get(feature.get("tracker_ref"))
            frames = pool.get("members", []) if pool else []
            if len(frames) != 1 or frames[0].get("feature") != feature:
                continue
            canonical = frames[0].get("canonical")
            if (type(canonical) is not dict or any(canonical.get(key) != feature.get(key)
                    for key in ("id", "systems_ref", "tracker_ref", "class_row_id"))
                    or pool.get("class_row_id") != feature.get("class_row_id")):
                continue
            identity = managed_resource_feature_identity(canonical)
            family, member = resolve_managed_resource_family_and_member(canonical)
        if (identity is None or type(member) is not dict
                or not _current_source_declares_counter(canonical, systems_service, pages)):
            continue
        # The original feature remains the physical selector and DTO binding;
        # the proved canonical frame only supplies managed member identity.
        if (physical_id(member, feature, authority.tracker_associations) != tracker
                or not identity[1]
                or identity[1] not in authority.verified_class_rows
                or not status.is_effective or status.reason != "derived_from_current_managed_owner"
                or type(status.effective) is not dict
                or type(status.raw) is not dict
                or status.effective.get("id") != tracker
                or status.effective.get("class_row_id") != identity[1]
                or type(status.effective.get("max")) is not int
                or type(status.raw.get("max")) is not int
                or status.raw["max"] != status.effective["max"]):
            continue
        index, row = observed[0]
        entry = {"index": index, "id": tracker, "max": status.effective["max"]}
        try:
            checked_rows(state, [entry])
        except ValueError:
            continue
        result.append(entry)
    checked_rows(state, result)
    return result


def _feature_entries(value, path=()):
    """Walk actual nested feature DTOs, retaining exact identity paths."""
    if type(value) is dict:
        if type(value.get("id")) is str:
            yield value, list(path)
        for key, child in value.items():
            if type(child) in (dict, list):
                yield from _feature_entries(child, (*path, key))
    elif type(value) is list:
        for index, child in enumerate(value):
            yield from _feature_entries(child, (*path, index))


class _UnsupportedResourceProjection(ValueError):
    """An explicit native DTO shape cannot safely expose this counter live."""


def build_supported_live_model(record, plan, sections, projection):
    """Admit actual per-counter DTO bindings, then build the final model once.

    Source/row eligibility is established by build_plan. Only explicit DTO
    admission failures are declined here; unexpected errors remain visible.
    An empty plan needs no counter DTO, so unsupported counters cannot poison
    otherwise valid preparation. The caller must use the filtered plan in its
    write constraints and baseline digest as well as the signed live model.
    """
    checked_rows(record.state_record.state, plan)
    supported = []
    for entry in plan:
        try:
            build_live_model(record, [entry], sections, projection)
        except _UnsupportedResourceProjection:
            continue
        supported.append(entry)
    return supported, build_live_model(record, supported, sections, projection)


def build_live_model(record, plan, sections, projection):
    """Bind native presentation positions before IDs disappear from previews."""
    state = record.state_record.state
    rows = checked_rows(state, plan)
    if type(sections) is not dict or type(projection) is not dict:
        raise _UnsupportedResourceProjection("Resource projection structure changed")
    model = {"schema_version": 1, "plan": plan, "roster": [], "sections": {}}
    if not rows:
        model["sections"] = {section: [] for section in sections
                             if section not in {"metadata", "issues", "write_constraints"}}
        return model
    roles = projection.get("capacity_resource_roles", {})
    if type(roles) is not dict:
        raise _UnsupportedResourceProjection("Resource role structure changed")
    retired = roles.get("retired_tracker_ids", [])
    if (type(retired) not in (list, tuple, set, frozenset)
            or any(type(value) is not str for value in retired)):
        raise _UnsupportedResourceProjection("Resource role structure changed")
    resources = state.get("resources", [])
    if type(resources) is not list or any(type(row) is not dict for row in resources):
        raise _UnsupportedResourceProjection("Resource roster structure changed")
    try:
        ordered = sorted([row for row in resources if row.get("id") not in retired],
            key=lambda row: (int(row.get("display_order") or 0), str(row.get("label") or "").lower()))[:3]
    except (TypeError, ValueError):
        # This is the existing DTO sort's scalar conversion, not a producer retry.
        raise _UnsupportedResourceProjection("Resource roster sort changed") from None
    metadata = sections.get("metadata")
    roster = metadata.get("roster") if type(metadata) is dict else None
    previews = roster.get("resource_preview") if type(roster) is dict else None
    if (type(previews) is not list or len(previews) != len(ordered)
            or any(type(preview) is not dict for preview in previews)):
        raise _UnsupportedResourceProjection("Resource roster structure changed")
    for index, row in enumerate(ordered):
        if row.get("id") in rows:
            if previews[index].get("value") != summarize_resource_value(rows[row["id"]]):
                raise _UnsupportedResourceProjection("Resource roster value changed")
            model["roster"].append({"id": row["id"], "index": index})
    feature_ids = {}
    for feature in record.definition.features:
        if feature.get("tracker_ref") in rows:
            feature_ids[feature["id"]] = feature["tracker_ref"]
    for section, selected in sections.items():
        if section in {"metadata", "issues", "write_constraints"}:
            continue
        if type(selected) is not dict:
            raise _UnsupportedResourceProjection("Resource section structure changed")
        bindings = []
        if "resources" in selected:
            if (type(selected["resources"]) is not list
                    or any(type(row) is not dict for row in selected["resources"])):
                raise _UnsupportedResourceProjection("Resource presentation changed")
            for index, row in enumerate(selected["resources"]):
                if row.get("id") in rows:
                    actual = rows[row["id"]]
                    if (row.get("can_edit") is not True or row.get("current") != actual["current"]
                            or row.get("max") != actual["max"]
                            or row.get("value") != summarize_resource_value(actual)):
                        raise _UnsupportedResourceProjection("Resource presentation changed")
                    bindings.append({"kind": "resource", "id": row["id"], "path": ["resources", index]})
        for feature, path in _feature_entries(selected.get("feature_groups", []), ("feature_groups",)):
            tracker = feature_ids.get(feature["id"])
            if tracker is None:
                continue
            if type(feature.get("metadata")) is not list:
                raise _UnsupportedResourceProjection("Resource feature summary is ambiguous")
            summary = summarize_linked_resource(rows[tracker])
            positions = [index for index, value in enumerate(feature["metadata"]) if value == summary]
            if len(positions) != 1 or feature.get("suppressed_historical"):
                raise _UnsupportedResourceProjection("Resource feature summary is ambiguous")
            bindings.append({"kind": "feature", "id": tracker, "feature_id": feature["id"],
                             "path": path, "index": positions[0]})
        model["sections"][section] = bindings
    return model


def _at(value, path):
    if type(path) is not list or not 1 <= len(path) <= 32:
        raise ValueError("Unsupported resource display path")
    for key in path:
        if ((type(value) is dict and type(key) is str and key in value)
                or (type(value) is list and type(key) is int and 0 <= key < len(value))):
            value = value[key]
        else:
            raise ValueError("Resource display structure changed")
    return value


def overlay(model, state, target, *, section=None):
    """Mutate an already detached presentation; all failures decline it."""
    if (type(model) is not dict or set(model) != {"schema_version", "plan", "roster", "sections"}
            or type(model["schema_version"]) is not int or model["schema_version"] != 1
            or type(model["roster"]) is not list or type(model["sections"]) is not dict):
        raise ValueError("Unsupported live resources")
    rows = checked_rows(state, model["plan"])
    if section is None:
        for binding in model["roster"]:
            if type(binding) is not dict or set(binding) != {"id", "index"} or binding["id"] not in rows:
                raise ValueError("Unsupported resource preview")
            preview = _at(target, ["resource_preview", binding["index"]])
            if type(preview) is not dict or type(preview.get("value")) is not str:
                raise ValueError("Resource preview structure changed")
            preview["value"] = summarize_resource_value(rows[binding["id"]])
        return
    bindings = model["sections"].get(section)
    if type(bindings) is not list:
        raise ValueError("Missing resource section")
    for binding in bindings:
        if type(binding) is not dict or binding.get("id") not in rows:
            raise ValueError("Unsupported resource display binding")
        row = rows[binding["id"]]
        dto = _at(target, binding.get("path"))
        if type(dto) is not dict:
            raise ValueError("Resource display structure changed")
        if binding.get("kind") == "resource" and set(binding) == {"kind", "id", "path"}:
            if (dto.get("id") != binding["id"] or dto.get("can_edit") is not True
                    or type(dto.get("max")) is not int or dto["max"] != row["max"]):
                raise ValueError("Resource display identity changed")
            dto.update(current=row["current"], value=summarize_resource_value(row))
        elif binding.get("kind") == "feature" and set(binding) == {"kind", "id", "feature_id", "path", "index"}:
            if dto.get("id") != binding["feature_id"] or type(dto.get("metadata")) is not list:
                raise ValueError("Resource feature identity changed")
            index = binding["index"]
            if type(index) is not int or not 0 <= index < len(dto["metadata"]):
                raise ValueError("Resource feature position changed")
            dto["metadata"][index] = summarize_linked_resource(row)
        else:
            raise ValueError("Unsupported resource display binding")
