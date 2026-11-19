"""Versioned declaration for an independent remaining-count primitive.

Current canonical source data opts in; source/owner/capacity qualification
remains mandatory. This capability supplies no actor permission or resource value.
"""
from __future__ import annotations


PRODUCER_VERSION = "source-counter-capability-v3"


def independent_remaining_counter():
    """Return fresh rule metadata without sharing its mutable action list."""
    return {"schema_version": 1, "kind": "independent_bounded_integer",
            "domain": "integer", "orientation": "remaining", "minimum": 0,
            "capacity_basis": "qualified_durable", "actions": ["set_current"],
            "effects": "none"}


def is_independent_remaining_counter(value):
    """Accept only the complete known contract; never infer missing semantics."""
    expected = independent_remaining_counter()
    if (type(value) is not dict or value.keys() != expected.keys()
            or type(value["schema_version"]) is not int or value["schema_version"] != 1
            or type(value["minimum"]) is not int or value["minimum"] != 0
            or type(value["actions"]) is not list or len(value["actions"]) != 1
            or type(value["actions"][0]) is not str or value["actions"][0] != "set_current"):
        return False
    return all(type(value[key]) is str and value[key] == expected[key]
               for key in ("kind", "domain", "orientation", "capacity_basis", "effects"))


def validate_optional_counter_capability(metadata):
    """Validate authored source metadata, never infer or copy a declaration."""
    if type(metadata) is not dict:
        raise ValueError("Source metadata must be an object.")
    if "counter_capability" in metadata and not is_independent_remaining_counter(
            metadata["counter_capability"]):
        raise ValueError(
            "Counter tracking metadata must use the complete supported independent remaining-count definition.")
