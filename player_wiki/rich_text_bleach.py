"""Parse lifetime handling for the pinned Bleach and vendored html5lib."""

from __future__ import annotations

from collections.abc import Callable
from types import FunctionType

import bleach


_LOCKED_BLEACH_VERSION = "6.4.0"
_LOCKED_HTML5LIB_VERSION = "1.1"
_CLEANER_TYPE = bleach.sanitizer.Cleaner
_CLEAN = (
    vars(_CLEANER_TYPE).get("clean")
    if _CLEANER_TYPE.__module__ == "bleach.sanitizer"
    else None
)
_CLEANER_INIT = vars(_CLEANER_TYPE).get("__init__")


def _method_declaration(owner_type: type, name: str):
    # These checks must never invoke a class-level descriptor.
    for base in owner_type.__mro__:
        declarations = vars(base)
        if name in declarations:
            return declarations[name]
    return None


def _locked_parser_types():
    if getattr(bleach, "__version__", None) != _LOCKED_BLEACH_VERSION:
        return None
    try:
        from bleach import html5lib_shim
        from bleach._vendor import html5lib

        if html5lib.__version__ != _LOCKED_HTML5LIB_VERSION:
            return None
        parser_type = html5lib_shim.BleachHTMLParser
        tree_type = html5lib.getTreeBuilder("etree")
        parse_fragment = _method_declaration(parser_type, "parseFragment")
        get_fragment = _method_declaration(tree_type, "getFragment")
        if not isinstance(parse_fragment, FunctionType) or not isinstance(get_fragment, FunctionType):
            return None
        return parser_type, parse_fragment, tree_type, get_fragment
    except (ImportError, AttributeError):
        return None


_LOCKED_PARSER_TYPES = _locked_parser_types()


def qualified_cleaner_method(
    cleaner_type: type[bleach.sanitizer.Cleaner],
) -> Callable[[bleach.sanitizer.Cleaner, str], str] | None:
    """Return the exact stock method that can share optimized string caches."""
    if (
        _LOCKED_PARSER_TYPES is None
        or not isinstance(_CLEAN, FunctionType)
        or _CLEAN.__module__ != "bleach.sanitizer"
        or cleaner_type is not _CLEANER_TYPE
        or getattr(bleach, "__version__", None) != _LOCKED_BLEACH_VERSION
        or vars(cleaner_type).get("clean") is not _CLEAN
        or vars(cleaner_type).get("__init__") is not _CLEANER_INIT
    ):
        return None

    parser_type, parse_fragment, tree_type, get_fragment = _LOCKED_PARSER_TYPES
    if (
        _method_declaration(parser_type, "parseFragment") is not parse_fragment
        or _method_declaration(tree_type, "getFragment") is not get_fragment
    ):
        return None
    return _CLEAN


def enable_reusable_cleaner(cleaner: bleach.sanitizer.Cleaner) -> bool:
    """Install the fragment hook after checking the actual stock instance."""
    if _LOCKED_PARSER_TYPES is None or getattr(cleaner.clean, "__func__", None) is not _CLEAN:
        return False

    parser_type, parse_fragment, tree_type, get_fragment_method = _LOCKED_PARSER_TYPES
    parser = getattr(cleaner, "parser", None)
    if (
        type(parser) is not parser_type
        or getattr(getattr(parser, "parseFragment", None), "__func__", None) is not parse_fragment
    ):
        return False
    tree = getattr(parser, "tree", None)
    if (
        type(tree) is not tree_type
        or getattr(getattr(tree, "getFragment", None), "__func__", None) is not get_fragment_method
    ):
        return False

    get_fragment = tree.getFragment

    def retain_fragment_owner():
        parsed_nodes = tuple(tree.openElements[0].childNodes)
        dom = get_fragment()
        if parsed_nodes:
            cleaner._rich_html_fragment_owner = parsed_nodes[0].parent
        return dom

    tree.getFragment = retain_fragment_owner
    return True


def _dispose_rich_html_fragment_owner(
    cleaner: bleach.sanitizer.Cleaner,
) -> None:
    fragment = cleaner.__dict__.pop("_rich_html_fragment_owner", None)
    if fragment is None:
        return
    pending_nodes = [fragment]
    parsed_nodes: list[object] = []
    seen_nodes: set[int] = set()
    while pending_nodes:
        node = pending_nodes.pop()
        if id(node) in seen_nodes:
            continue
        seen_nodes.add(id(node))
        parsed_nodes.append(node)
        pending_nodes.extend(tuple(getattr(node, "_childNodes", ())))
    for node in reversed(parsed_nodes):
        if hasattr(node, "parent"):
            node.parent = None
        node.__dict__.clear()


def dispose_reusable_cleaner(cleaner: bleach.sanitizer.Cleaner) -> None:
    """Sever Bleach 6.4/html5lib request-owned parser cycles."""

    parser = getattr(cleaner, "parser", None)
    if parser is not None:
        release_cleaner_parse(cleaner)
        phases = tuple(getattr(parser, "phases", {}).values())
        for phase in phases:
            phase.parser = None
            phase.tree = None
            phase_slots = {
                slot
                for phase_type in type(phase).__mro__
                for slot in (
                    (getattr(phase_type, "__slots__", ()),)
                    if isinstance(getattr(phase_type, "__slots__", ()), str)
                    else getattr(phase_type, "__slots__", ())
                )
            }
            if "processSpaceCharacters" in phase_slots:
                phase.processSpaceCharacters = None
            if "originalPhase" in phase_slots:
                phase.originalPhase = None
            if "characterTokens" in phase_slots:
                phase.characterTokens.clear()
            phase._Phase__startTagCache.clear()
            phase._Phase__endTagCache.clear()

        tree = getattr(parser, "tree", None)
        if tree is not None:
            tree.__dict__.clear()
        parser.__dict__.clear()

    serializer = getattr(cleaner, "serializer", None)
    if serializer is not None:
        serializer.__dict__.clear()
    cleaner.__dict__.clear()


def release_cleaner_parse(
    cleaner: bleach.sanitizer.Cleaner,
) -> None:
    """Release one completed html5lib parse while retaining its request Cleaner."""

    parser = getattr(cleaner, "parser", None)
    if parser is None:
        return
    _dispose_rich_html_fragment_owner(cleaner)
    tokenizer = getattr(parser, "tokenizer", None)
    if tokenizer is not None:
        stream = getattr(tokenizer, "stream", None)
        if stream is not None:
            inner_stream = getattr(stream, "_inner_stream", None)
            if inner_stream is not None:
                inner_stream.__dict__.clear()
            stream.__dict__.clear()
        tokenizer.__dict__.clear()
        parser.tokenizer = None

    tree = getattr(parser, "tree", None)
    if tree is None:
        return
    pending_nodes = [getattr(tree, "document", None)]
    seen_nodes: set[int] = set()
    while pending_nodes:
        node = pending_nodes.pop()
        if node is None or id(node) in seen_nodes:
            continue
        seen_nodes.add(id(node))
        pending_nodes.extend(tuple(getattr(node, "_childNodes", ())))
        node.__dict__.clear()
    tree.document = None
    tree.openElements.clear()
    tree.activeFormattingElements.clear()
