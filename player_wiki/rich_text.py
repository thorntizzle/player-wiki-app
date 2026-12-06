from __future__ import annotations

from collections import Counter, OrderedDict
from collections.abc import Callable, Collection, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
from hashlib import sha256
from html import unescape
from html.parser import HTMLParser
import re
import sys
from threading import Lock
import unicodedata
from typing import Any
from urllib.parse import unquote

import bleach
from flask import g, has_request_context
from markdown import Markdown
from markdown.htmlparser import HTMLExtractor
from markupsafe import Markup

from .rich_text_bleach import (
    dispose_reusable_cleaner,
    enable_reusable_cleaner,
    qualified_cleaner_method,
    release_cleaner_parse,
)


# Rich-text fields may contain Markdown plus this deliberately small HTML vocabulary.
# Plain-text fields do not pass through this module and remain Jinja-escaped.
ALLOWED_RICH_TEXT_TAGS = frozenset(
    {
        "a",
        "article",
        "b",
        "blockquote",
        "br",
        "caption",
        "code",
        "dd",
        "del",
        "div",
        "dl",
        "dt",
        "em",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "hr",
        "i",
        "img",
        "kbd",
        "li",
        "ol",
        "p",
        "pre",
        "s",
        "section",
        "span",
        "strong",
        "sub",
        "sup",
        "table",
        "tbody",
        "td",
        "tfoot",
        "th",
        "thead",
        "tr",
        "ul",
    }
)

ALLOWED_LINK_PROTOCOLS = frozenset({"http", "https", "mailto"})
ALLOWED_IMAGE_PROTOCOLS = frozenset({"http", "https"})

_CLASS_VALUE_PATTERN = re.compile(r"\A[A-Za-z0-9_-]+(?:\s+[A-Za-z0-9_-]+)*\Z")
_ID_VALUE_PATTERN = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9_.:-]*\Z")
_ASCII_CONTROL_OR_SPACE_PATTERN = re.compile(r"[\x00-\x20\x7f]+")
_HTML_FIELD_NAMES = frozenset({"html", "body_html", "rendered_html"})
_INLINE_CODE_PATTERN = re.compile(
    r"(?<![\\`])(?:\\\\)*(?P<fence>`+)(?!`)(?P<body>[^\r\n]*?)(?<!`)(?P=fence)(?!`)",
)
_MARKDOWN_AUTOLINK_PATTERN = re.compile(
    r"<(?:(?:https?://|mailto:)[^<>\s]+|[A-Z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Z0-9.-]+\.[A-Z]{2,})>",
    re.IGNORECASE,
)
_RICH_HTML_REQUEST_CACHE_MAX_ENTRIES = 128
_RICH_HTML_SHARED_CACHE_MAX_ENTRIES = 8192
_RICH_HTML_SHARED_CACHE_MAX_BYTES = 16 * 1024 * 1024
_RICH_HTML_SHARED_CACHE_MAX_VALUE_CHARS = 128 * 1024
_RICH_HTML_SHARED_CACHE = OrderedDict()
_RICH_HTML_SHARED_CACHE_BYTES = 0
_RICH_HTML_SHARED_CACHE_LOCK = Lock()
type _CleanMethod = Callable[[bleach.sanitizer.Cleaner, str], str]
_RICH_HTML_PREPARATION_CACHE = ContextVar("rich_html_preparation_cache", default=False)


@contextmanager
def preparation_rich_html_cache() -> Iterator[None]:
    """Permit bounded pure-string reuse during one synchronous compilation.

    Preparation has no HTTP request. Only the compiler enables this scope;
    source observations and their closing checks still interpret current rows.
    No Cleaner or mutable model is shared, and all exits restore the caller's
    enablement. Cached strings retain the existing process cache bounds/key.
    """
    token = _RICH_HTML_PREPARATION_CACHE.set(True)
    try:
        yield
    finally:
        _RICH_HTML_PREPARATION_CACHE.reset(token)


def _build_rich_html_cleaner(
    cleaner_type: type[bleach.sanitizer.Cleaner],
) -> bleach.sanitizer.Cleaner:
    return cleaner_type(
        tags=ALLOWED_RICH_TEXT_TAGS,
        attributes=_allow_rich_text_attribute,
        protocols=ALLOWED_LINK_PROTOCOLS,
        strip=True,
        strip_comments=True,
    )


def cleanup_request_rich_text_resources() -> None:
    """Release request-local rich-text caches without invoking cyclic GC."""

    if not has_request_context():
        return
    request_cache = g.pop("_rich_html_sanitizer_cache", None)
    if isinstance(request_cache, dict):
        request_cache.clear()
    _dispose_request_cleaner()


def _dispose_request_cleaner() -> None:
    cleaner = g.pop("_rich_html_cleaner", None)
    if cleaner is not None:
        dispose_reusable_cleaner(cleaner)


def _normalize_markdown_for_block_classification(source: str, *, tab_length: int = 4) -> tuple[str, list[int]]:
    """Mirror Python-Markdown newline/tab normalization while retaining source offsets."""

    normalized_parts: list[str] = []
    source_boundaries = [0]
    column = 0
    source_index = 0
    while source_index < len(source):
        character = source[source_index]
        if character in {"\x02", "\x03"}:
            source_index += 1
            source_boundaries[-1] = source_index
            continue
        if character == "\r":
            consumed = 2 if source_index + 1 < len(source) and source[source_index + 1] == "\n" else 1
            source_index += consumed
            normalized_parts.append("\n")
            source_boundaries.append(source_index)
            column = 0
            continue
        if character == "\n":
            source_index += 1
            normalized_parts.append("\n")
            source_boundaries.append(source_index)
            column = 0
            continue
        if character == "\t":
            source_index += 1
            spaces = tab_length - (column % tab_length)
            for space_index in range(spaces):
                normalized_parts.append(" ")
                source_boundaries.append(
                    source_index if space_index == spaces - 1 else source_index - 1
                )
            column += spaces
            continue
        source_index += 1
        normalized_parts.append(character)
        source_boundaries.append(source_index)
        column += 1
    return "".join(normalized_parts), source_boundaries


def _markdown_leading_indent_width(value: str, *, tab_length: int = 4) -> int:
    column = 0
    for character in value:
        if character == " ":
            column += 1
        elif character == "\t":
            column += tab_length - (column % tab_length)
        else:
            break
    return column


def _python_markdown_fenced_spans(source: str) -> list[tuple[int, int]]:
    """Return source-stable spans accepted by Python-Markdown's fenced preprocessor."""

    parser = Markdown(extensions=["fenced_code", "tables", "sane_lists"])
    fenced_processor = next(
        processor
        for processor in parser.preprocessors
        if processor.__class__.__name__ == "FencedBlockPreprocessor"
    )
    compiled_pattern = fenced_processor.FENCED_BLOCK_RE
    accepted_spans: list[tuple[int, int]] = []

    def accepts_exact_candidate(candidate: str) -> bool:
        candidate_parser = Markdown(extensions=["fenced_code", "tables", "sane_lists"])
        candidate_processor = next(
            processor
            for processor in candidate_parser.preprocessors
            if processor.__class__.__name__ == "FencedBlockPreprocessor"
        )
        candidate_pattern = candidate_processor.FENCED_BLOCK_RE
        current_match: list[Any] = [None]
        accepted_candidate_spans: list[tuple[int, int]] = []

        class RecordingFencePattern:
            def search(self, value: str, index: int = 0):
                match = candidate_pattern.search(value, index)
                current_match[0] = match
                return match

        original_store = candidate_parser.htmlStash.store

        def record_accepted_fence(html: Any) -> str:
            match = current_match[0]
            if match is not None:
                accepted_candidate_spans.append(match.span())
            return original_store(html)

        candidate_processor.FENCED_BLOCK_RE = RecordingFencePattern()
        candidate_parser.htmlStash.store = record_accepted_fence
        candidate_processor.run(candidate.split("\n"))
        return (0, len(candidate)) in accepted_candidate_spans

    search_index = 0
    while search_index < len(source):
        match = compiled_pattern.search(source, search_index)
        if match is None:
            break
        if accepts_exact_candidate(match.group(0)):
            accepted_spans.append(match.span())
            search_index = match.end()
        else:
            search_index = match.start() + 1
    return accepted_spans


def _decode_url_for_policy(value: str) -> str:
    decoded = unicodedata.normalize("NFKC", unescape(str(value or "")))
    for _ in range(3):
        next_value = unquote(decoded)
        if next_value == decoded:
            break
        decoded = next_value
    return decoded


def _is_allowed_url(value: str, *, allowed_protocols: Collection[str]) -> bool:
    decoded = _decode_url_for_policy(value)
    compact = _ASCII_CONTROL_OR_SPACE_PATTERN.sub("", decoded).replace("\\", "/")
    lowered = compact.casefold()
    if not lowered or lowered.startswith("//"):
        return False

    for protocol in allowed_protocols:
        if lowered.startswith(f"{protocol}:"):
            return True

    if lowered.startswith(("#", "/", "./", "../", "?")):
        return True

    first_delimiter = min(
        (index for index in (lowered.find("/"), lowered.find("?"), lowered.find("#")) if index >= 0),
        default=len(lowered),
    )
    return ":" not in lowered[:first_delimiter]


def _allow_rich_text_attribute(tag: str, name: str, value: str) -> bool:
    normalized_name = name.casefold()
    if normalized_name == "class":
        return bool(_CLASS_VALUE_PATTERN.fullmatch(value.strip()))
    if normalized_name == "id":
        return tag in {"article", "h1", "h2", "h3", "h4", "h5", "h6", "section"} and bool(
            _ID_VALUE_PATTERN.fullmatch(value.strip())
        )
    if normalized_name == "title":
        return tag in {"a", "abbr", "img"}
    if normalized_name == "href":
        return tag == "a" and _is_allowed_url(value, allowed_protocols=ALLOWED_LINK_PROTOCOLS)
    if normalized_name == "src":
        return tag == "img" and _is_allowed_url(value, allowed_protocols=ALLOWED_IMAGE_PROTOCOLS)
    if normalized_name == "alt":
        return tag == "img"
    if normalized_name in {"height", "width"}:
        return tag == "img" and value.strip().isdigit()
    if normalized_name in {"colspan", "rowspan"}:
        return tag in {"td", "th"} and value.strip().isdigit()
    if normalized_name == "scope":
        return tag == "th" and value.casefold() in {"col", "colgroup", "row", "rowgroup"}
    return False


def _rich_html_shared_key(source: str, clean: _CleanMethod):
    # Policy changes cannot reuse text sanitized under different allowlists.
    return (frozenset(ALLOWED_RICH_TEXT_TAGS), frozenset(ALLOWED_LINK_PROTOCOLS),
            frozenset(ALLOWED_IMAGE_PROTOCOLS), _allow_rich_text_attribute,
            _build_rich_html_cleaner, clean,
            _is_allowed_url, _decode_url_for_policy,
            (_CLASS_VALUE_PATTERN.pattern, _CLASS_VALUE_PATTERN.flags),
            (_ID_VALUE_PATTERN.pattern, _ID_VALUE_PATTERN.flags),
            (_ASCII_CONTROL_OR_SPACE_PATTERN.pattern, _ASCII_CONTROL_OR_SPACE_PATTERN.flags), source)


def _rich_html_shared_get(source: str, clean: _CleanMethod) -> str | None:
    if ((not has_request_context() and not _RICH_HTML_PREPARATION_CACHE.get())
            or len(source) > _RICH_HTML_SHARED_CACHE_MAX_VALUE_CHARS
            or _RICH_HTML_SHARED_CACHE_MAX_ENTRIES <= 0 or _RICH_HTML_SHARED_CACHE_MAX_BYTES <= 0):
        return None
    key = _rich_html_shared_key(source, clean)
    with _RICH_HTML_SHARED_CACHE_LOCK:
        cached = _RICH_HTML_SHARED_CACHE.get(key)
        if cached is not None:
            _RICH_HTML_SHARED_CACHE.move_to_end(key)
            return cached[0]
    return None


def _rich_html_shared_put(source: str, sanitized: str, clean: _CleanMethod) -> None:
    global _RICH_HTML_SHARED_CACHE_BYTES
    if ((not has_request_context() and not _RICH_HTML_PREPARATION_CACHE.get()) or
            max(len(source), len(sanitized)) > _RICH_HTML_SHARED_CACHE_MAX_VALUE_CHARS
            or _RICH_HTML_SHARED_CACHE_MAX_ENTRIES <= 0):
        return
    key = _rich_html_shared_key(source, clean)
    charge = (sys.getsizeof(source) + sys.getsizeof(sanitized) + sys.getsizeof(key)
              + sum(sys.getsizeof(item) for item in key if isinstance(item, tuple)) + 256)
    if charge > _RICH_HTML_SHARED_CACHE_MAX_BYTES:
        return
    with _RICH_HTML_SHARED_CACHE_LOCK:
        prior = _RICH_HTML_SHARED_CACHE.pop(key, None)
        if prior is not None:
            _RICH_HTML_SHARED_CACHE_BYTES -= prior[1]
        while _RICH_HTML_SHARED_CACHE and (
                len(_RICH_HTML_SHARED_CACHE) >= _RICH_HTML_SHARED_CACHE_MAX_ENTRIES
                or _RICH_HTML_SHARED_CACHE_BYTES + charge > _RICH_HTML_SHARED_CACHE_MAX_BYTES):
            _old_key, (_old_value, old_charge) = _RICH_HTML_SHARED_CACHE.popitem(last=False)
            _RICH_HTML_SHARED_CACHE_BYTES -= old_charge
        _RICH_HTML_SHARED_CACHE[key] = (sanitized, charge)
        _RICH_HTML_SHARED_CACHE_BYTES += charge


def _sanitize_rich_html_uncached(
    source: str,
    cleaner_type: type[bleach.sanitizer.Cleaner],
    clean: _CleanMethod,
) -> tuple[str, bool]:
    in_request = has_request_context()
    cleaner = getattr(g, "_rich_html_cleaner", None) if in_request else None
    if cleaner is None:
        cleaner = _build_rich_html_cleaner(cleaner_type)
        if not enable_reusable_cleaner(cleaner):
            return cleaner.clean(source), False
        if in_request:
            g._rich_html_cleaner = cleaner

    try:
        sanitized = clean(cleaner, source)
        if in_request:
            release_cleaner_parse(cleaner)
        else:
            dispose_reusable_cleaner(cleaner)
    except BaseException:
        if in_request:
            g.pop("_rich_html_cleaner", None)
        try:
            dispose_reusable_cleaner(cleaner)
        except Exception:
            pass
        raise
    return sanitized, True


def sanitize_rich_html(value: Any) -> str:
    """Return allowlisted presentation HTML safe for every legacy and current read path."""

    source = str(value or "")
    cleaner_type = bleach.sanitizer.Cleaner
    clean = qualified_cleaner_method(cleaner_type)
    if clean is None:
        if has_request_context():
            _dispose_request_cleaner()
        return _build_rich_html_cleaner(cleaner_type).clean(source)

    request_cache: dict[str, str] | None = None
    if has_request_context():
        cached = getattr(g, "_rich_html_sanitizer_cache", None)
        if isinstance(cached, dict):
            request_cache = cached
            if source in request_cache:
                return request_cache[source]
        else:
            request_cache = {}
            g._rich_html_sanitizer_cache = request_cache

    sanitized = _rich_html_shared_get(source, clean)
    if sanitized is None:
        sanitized, cacheable = _sanitize_rich_html_uncached(source, cleaner_type, clean)
        if not cacheable:
            return sanitized
        _rich_html_shared_put(source, sanitized, clean)
    if request_cache is not None and _RICH_HTML_REQUEST_CACHE_MAX_ENTRIES > 0:
        if (
            source not in request_cache
            and len(request_cache) >= _RICH_HTML_REQUEST_CACHE_MAX_ENTRIES
        ):
            request_cache.pop(next(iter(request_cache)))
        request_cache[source] = sanitized
    return sanitized


def sanitize_rich_markdown(value: Any) -> str:
    """Preserve Markdown source while removing active raw HTML embedded in it."""

    source = str(value or "")
    protected_fragments: list[str] = []
    protected_fence_line_breaks: list[tuple[str, str]] = []
    token_prefix = f"RICHMARKDOWNPROTECTED{sha256(source.encode('utf-8')).hexdigest()[:16]}"
    while token_prefix in source:
        token_prefix += "X"

    def protect(fragment: str) -> str:
        token = f"{token_prefix}{len(protected_fragments)}END"
        protected_fragments.append(fragment)
        return token

    fence_classification_source, fence_source_boundaries = _normalize_markdown_for_block_classification(
        source
    )
    fenced_parts: list[str] = []
    source_cursor = 0
    for classification_start, classification_end in _python_markdown_fenced_spans(
        fence_classification_source
    ):
        if (
            classification_start < 0
            or classification_end < classification_start
            or classification_end >= len(fence_source_boundaries)
        ):
            fenced_parts = [sanitize_rich_html(source)]
            source_cursor = len(source)
            break
        fence_start = fence_source_boundaries[classification_start]
        fence_end = fence_source_boundaries[classification_end]
        if fence_start < source_cursor or fence_end < fence_start or fence_end > len(source):
            fenced_parts = [sanitize_rich_html(source)]
            source_cursor = len(source)
            break
        fenced_parts.append(source[source_cursor:fence_start])
        fenced_parts.append(protect(source[fence_start:fence_end]))
        if source.startswith("\r\n", fence_end):
            original_line_break = "\r\n"
        elif fence_end < len(source) and source[fence_end] in {"\r", "\n"}:
            original_line_break = source[fence_end]
        else:
            original_line_break = ""
        if original_line_break:
            line_break_marker = (
                f"{token_prefix}FENCEBREAK{len(protected_fence_line_breaks)}END"
            )
            protected_fence_line_breaks.append((line_break_marker, original_line_break))
            fenced_parts.append(line_break_marker + "\n")
        source_cursor = fence_end + len(original_line_break)
    fenced_parts.append(source[source_cursor:])
    fenced_protected_source = "".join(fenced_parts)
    html_classification_source, html_source_boundaries = _normalize_markdown_for_block_classification(
        fenced_protected_source
    )
    markdown_parser = Markdown()
    html_extractor = HTMLExtractor(markdown_parser)
    html_extractor.feed(html_classification_source)
    html_extractor.close()
    html_block_parts: list[str] = []
    source_cursor = 0
    classification_cursor = 0
    for raw_html_block in markdown_parser.htmlStash.rawHtmlBlocks:
        raw_html_text = str(raw_html_block)
        classification_start = html_classification_source.find(
            raw_html_text,
            classification_cursor,
        )
        if classification_start < 0:
            # Conservatively clean the full source if Python-Markdown ever returns
            # a block that cannot be mapped back to its exact source fragment.
            html_block_parts = [sanitize_rich_html(fenced_protected_source)]
            source_cursor = len(fenced_protected_source)
            break
        classification_end = classification_start + len(raw_html_text)
        block_start = html_source_boundaries[classification_start]
        block_end = html_source_boundaries[classification_end]
        html_block_parts.append(fenced_protected_source[source_cursor:block_start])
        html_block_parts.append(
            protect(sanitize_rich_html(fenced_protected_source[block_start:block_end]))
        )
        source_cursor = block_end
        classification_cursor = classification_end
    html_block_parts.append(fenced_protected_source[source_cursor:])
    html_block_protected_source = "".join(html_block_parts)

    source_lines = html_block_protected_source.splitlines(keepends=True)
    classification_lines = list(source_lines)
    indented_line_markers: dict[int, str] = {}
    for line_index, line in enumerate(source_lines):
        line_without_ending = line.rstrip("\r\n")
        if (
            not line_without_ending.strip()
            or "<" not in line_without_ending
            or _markdown_leading_indent_width(line_without_ending) < 4
        ):
            continue
        line_ending = line[len(line_without_ending) :]
        markup_start = line_without_ending.find("<")
        markup_end = line_without_ending.rfind(">")
        line_prefix = line_without_ending[:markup_start]
        line_suffix = (
            line_without_ending[markup_end + 1 :]
            if markup_end >= markup_start
            else ""
        )
        marker = f"{token_prefix}INDENTCHECK{line_index}END"
        indented_line_markers[line_index] = marker
        classification_lines[line_index] = f"{line_prefix}{marker}{line_suffix}{line_ending}"

    classified_html = Markdown(extensions=["fenced_code", "tables", "sane_lists"]).convert(
        "".join(classification_lines)
    )

    def marker_is_rendered_as_code(marker: str) -> bool:
        marker_position = classified_html.find(marker)
        if marker_position < 0:
            return False
        code_start = classified_html.rfind("<code", 0, marker_position)
        code_end = classified_html.rfind("</code>", 0, marker_position)
        if code_start <= code_end:
            return False
        return classified_html.find(">", code_start, marker_position) >= 0

    protected_lines = []
    for line_index, line in enumerate(source_lines):
        marker = indented_line_markers.get(line_index)
        if marker and marker_is_rendered_as_code(marker):
            protected_lines.append(protect(line))
        else:
            protected_lines.append(line)

    protected_source = "".join(protected_lines)
    protected_source = _INLINE_CODE_PATTERN.sub(
        lambda match: protect(match.group(0)),
        protected_source,
    )
    protected_source = _MARKDOWN_AUTOLINK_PATTERN.sub(
        lambda match: protect(match.group(0)),
        protected_source,
    )
    sanitized = sanitize_rich_html(protected_source)
    for index in range(len(protected_fragments) - 1, -1, -1):
        fragment = protected_fragments[index]
        sanitized = sanitized.replace(f"{token_prefix}{index}END", fragment)
    for line_break_marker, original_line_break in protected_fence_line_breaks:
        sanitized = sanitized.replace(line_break_marker + "\n", original_line_break)
    return sanitized


def safe_rich_html(value: Any) -> Markup:
    """Jinja filter: sanitize first, then mark only the sanitized result as renderable HTML."""

    return Markup(sanitize_rich_html(value))


class _WikiArticleLayout(HTMLParser):
    """Insert table regions and heading links into sanitized article HTML."""

    _heading_tags = {"h2", "h3", "h4", "h5", "h6"}

    def __init__(self, source: str, index_headings: bool) -> None:
        super().__init__(convert_charrefs=False)
        self.source = source
        self.index_headings = index_headings
        self.line_starts = [0, *(match.end() for match in re.finditer("\n", source))]
        self.insertions: list[tuple[int, str]] = []
        self.table_number = 0
        self.ids: Counter[str] = Counter()
        self.current_heading: tuple[str, int, str | None] | None = None
        self.heading_parts: list[str] = []
        self.headings: list[tuple[int, str | None, str]] = []

    def _offset(self) -> int:
        line, column = self.getpos()
        return self.line_starts[line - 1] + column

    def handle_starttag(self, tag, attrs) -> None:
        if tag == "table":
            self.table_number += 1
            self.insertions.append((
                self._offset(),
                '<div class="wiki-table-scroll" data-wiki-table-scroll tabindex="0" '
                f'role="region" aria-label="Table {self.table_number}">',
            ))
        if self.index_headings:
            element_id = dict(attrs).get("id")
            if element_id:
                self.ids[element_id] += 1
            if tag in self._heading_tags:
                self.current_heading = (tag, self._offset() + len(tag) + 1, element_id)
                self.heading_parts.clear()

    def handle_endtag(self, tag) -> None:
        if tag == "table":
            self.insertions.append((self.source.index(">", self._offset()) + 1, "</div>"))
        if self.current_heading and self.current_heading[0] == tag:
            _, offset, anchor = self.current_heading
            title = " ".join("".join(self.heading_parts).split())
            if title:
                self.headings.append((offset, anchor, title))
            self.current_heading = None

    def handle_data(self, text: str) -> None:
        if self.current_heading:
            self.heading_parts.append(text)

    def handle_entityref(self, name: str) -> None:
        self.handle_data(unescape(f"&{name};"))

    def handle_charref(self, name: str) -> None:
        self.handle_data(unescape(f"&#{name};"))

    def _index_headings(self) -> list[tuple[str, str]]:
        contents = []
        next_suffixes: dict[str, int] = {}
        for offset, anchor, title in self.headings:
            attrs = ' tabindex="-1" data-focus-on-arrival'
            if anchor:
                if self.ids[anchor] != 1:
                    continue
            else:
                normalized = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode("ascii")
                slug = re.sub(r"[^a-z0-9]+", "-", normalized.lower()).strip("-")
                base = f"wiki-topic-{slug or 'section'}"
                anchor = base
                suffix = next_suffixes.get(base, 2)
                while anchor in self.ids:
                    anchor = f"{base}-{suffix}"
                    suffix += 1
                next_suffixes[base] = suffix
                self.ids[anchor] = 1
                attrs = f' id="{anchor}"{attrs}'
            self.insertions.append((offset, attrs))
            contents.append((anchor, title))
        return contents

    def render(self) -> tuple[Markup, list[tuple[str, str]]]:
        self.feed(self.source)
        self.close()
        contents = self._index_headings()
        pieces = []
        cursor = 0
        for offset, markup in sorted(self.insertions, key=lambda insertion: insertion[0]):
            pieces.extend((self.source[cursor:offset], markup))
            cursor = offset
        pieces.append(self.source[cursor:])
        return Markup("".join(pieces)), contents if len(contents) >= 4 else []


def wiki_article_presentation(value: Any, index_headings: bool = False) -> tuple[Markup, list[tuple[str, str]]]:
    sanitized = sanitize_rich_html(value)
    if "<table" in sanitized or (index_headings and re.search(r"<h[2-6](?:\s|>)", sanitized)):
        return _WikiArticleLayout(sanitized, index_headings).render()
    return Markup(sanitized), []


def wiki_article_html(value: Any) -> Markup:
    """Keep Wiki article tables bounded without changing the shared rich-text policy."""
    return wiki_article_presentation(value)[0]


def sanitize_nested_html_fields(value: Any, *, field_name: str = "") -> Any:
    """Copy structured Systems content and sanitize only declared HTML fragments."""

    if isinstance(value, dict):
        return {
            key: sanitize_nested_html_fields(item, field_name=str(key))
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [sanitize_nested_html_fields(item, field_name=field_name) for item in value]
    if isinstance(value, tuple):
        return tuple(sanitize_nested_html_fields(item, field_name=field_name) for item in value)
    normalized_field_name = field_name.casefold()
    if isinstance(value, str) and (
        normalized_field_name in _HTML_FIELD_NAMES or normalized_field_name.endswith("_html")
    ):
        return sanitize_rich_html(value)
    return deepcopy(value)


def sanitize_selected_markdown_fields(value: Any, field_names: Collection[str]) -> Any:
    """Copy a structured payload and sanitize only explicitly named Markdown fields."""

    normalized_names = {str(name).casefold() for name in field_names}

    def sanitize_item(item: Any, *, field_name: str = "") -> Any:
        if isinstance(item, dict):
            return {key: sanitize_item(child, field_name=str(key)) for key, child in item.items()}
        if isinstance(item, list):
            return [sanitize_item(child, field_name=field_name) for child in item]
        if isinstance(item, tuple):
            return tuple(sanitize_item(child, field_name=field_name) for child in item)
        if isinstance(item, str) and field_name.casefold() in normalized_names:
            return sanitize_rich_markdown(item)
        return deepcopy(item)

    return sanitize_item(value)
