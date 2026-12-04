"""Identify the presentation format shared by both Character Markdown exports."""
from __future__ import annotations

from itertools import islice


PRESENTATION_MARKDOWN_MARKER = "<!-- CPW Character presentation export -->"

_LEGACY_HEADER_FIELDS = frozenset({"Campaign slug", "Character slug", "System", "Status", "State revision"})
_LEGACY_OPENING_SECTIONS = ("## Identity", "## At a Glance", "## Abilities and Skills", "## Proficiencies")


def is_presentation_markdown(text: str) -> bool:
    lines = (line.strip() for line in text.lstrip("\ufeff").splitlines() if line.strip())
    line = next(lines, "")
    if line == "---":
        for line in lines:
            if line in {"---", "..."}:
                break
        else:
            return False
        line = next(lines, "")
    while line.startswith("<!--"):
        if line == PRESENTATION_MARKDOWN_MARKER:
            return True
        while not line.endswith("-->"):
            line = next(lines, "")
            if not line:
                return False
        line = next(lines, "")
    if line.startswith("# "):
        line = next(lines, "")
    if line == PRESENTATION_MARKDOWN_MARKER:
        return True

    # Old exports can omit the document title when the stored name is blank.
    # Recognize their complete presentation structure, including the generated
    # sections that do not belong to the normal source sheet grammar.
    fields = set()
    while line.startswith("- **"):
        label, separator, value = line[4:].partition(":** ")
        if not separator or not value:
            return False
        fields.add(label)
        line = next(lines, "")
    if line != _LEGACY_OPENING_SECTIONS[0] or not _LEGACY_HEADER_FIELDS <= fields:
        return False
    headings = (heading for heading in lines if heading.startswith("## "))
    if tuple(islice(headings, len(_LEGACY_OPENING_SECTIONS) - 1)) != _LEGACY_OPENING_SECTIONS[1:]:
        return False
    return (
        "## Character Notes and Reference" in headings
        and "## Source" in headings
    )
