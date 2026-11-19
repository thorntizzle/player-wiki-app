"""Source-bound link metadata and fresh, native-rendered player Notes.

Only visible campaign aliases and static reference counts are prepared. Player
text comes from the caller's current live-state observation, never this model.
"""
from __future__ import annotations

from flask import has_request_context

from .character_presenter import render_campaign_markdown, _campaign_alias_identity
from .models import WikiLinkIndex
from .repository import build_alias_index


def _checked_model(model):
    if (type(model) is not dict or set(model) != {
            "schema_version", "canonical_routes", "unique_targets", "reference_count"}
            or type(model["schema_version"]) is not int or model["schema_version"] != 1
            or type(model["reference_count"]) is not int or model["reference_count"] < 0
            or type(model["canonical_routes"]) is not list
            or any(type(route) is not str or not route for route in model["canonical_routes"])
            or len(set(model["canonical_routes"])) != len(model["canonical_routes"])
            or type(model["unique_targets"]) is not dict):
        raise ValueError("Unsupported prepared Notes model")
    routes = frozenset(model["canonical_routes"])
    if any(type(key) is not str or not key or type(value) is not str or value not in routes
           for key, value in model["unique_targets"].items()):
        raise ValueError("Unsupported prepared Notes aliases")
    return WikiLinkIndex(canonical_routes=routes, unique_targets=dict(model["unique_targets"]))


def prepare_notes_model(campaign, notes_section):
    """Capture the real native visible alias index in the worker source phase."""
    if has_request_context():
        raise ValueError("Prepared Notes require worker preparation")
    references = notes_section.get("reference_sections") if type(notes_section) is dict else None
    if (type(references) is not list or any(type(row) is not dict
            or set(row) != {"title", "html"}
            or type(row["title"]) is not str or type(row["html"]) is not str for row in references)):
        raise ValueError("Unsupported prepared Notes references")
    index = build_alias_index(campaign)
    model = {"schema_version": 1, "canonical_routes": sorted(index.canonical_routes),
             "unique_targets": dict(index.unique_targets), "reference_count": len(references)}
    _checked_model(model)
    return model


def render_live_notes(campaign, model, state):
    """Render only the current string leaf with the unchanged native sanitizer."""
    index = _checked_model(model)
    notes = state.get("notes") if type(state) is dict else None
    if type(notes) is not dict or type(notes.get("player_notes_markdown")) is not str:
        raise ValueError("Unsupported live player Notes")
    text = notes["player_notes_markdown"]
    html = render_campaign_markdown(campaign, text, _alias_index=index,
                                   _alias_identity=_campaign_alias_identity(index))
    if type(html) is not str:
        raise ValueError("Unsupported rendered player Notes")
    return text, html, model["reference_count"] + int(bool(html))
