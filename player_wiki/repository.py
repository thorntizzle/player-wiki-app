from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache
from html import escape, unescape
from pathlib import Path
from typing import Any
from urllib.parse import quote
from xml.etree.ElementTree import Element

import markdown
import yaml
from markdown.extensions import Extension
from markdown.extensions.tables import TableExtension, TableProcessor
from markdown.inlinepatterns import HtmlInlineProcessor, InlineProcessor
from markdown.util import AtomicString, HTML_PLACEHOLDER_RE, INLINE_PLACEHOLDER_RE

# Capture the fixed native parser recipe during app imports, before extensions
# can configure YAML callbacks. Each call still supplies its selected callback.
from .pure_observations import load_yaml_text

from .models import Campaign, Page, WikiLinkIndex, is_session_summary_page, page_sort_key, session_summary_sort_key
from .rich_text import sanitize_rich_html
from .system_policy import default_systems_library_slug, normalize_system_code

FRONTMATTER_PATTERN = re.compile(r"\A---\s*\n(.*?)\n---\s*\n?", re.DOTALL)
OBSIDIAN_LINK_PATTERN = re.compile(r"\[\[([^\]]+)\]\]")
WIKI_MARKDOWN_EXTENSIONS = ("fenced_code", "sane_lists")
_ANCHOR_HREF_PATTERN = re.compile(r'(<a\b[^>]*?\shref=")([^"]*)(")')
_WIKILINK_TABLE_PATTERN = re.compile(r"\[\[(?:\\.|[^\]\\])+\]\]")
_MARKDOWN_ESCAPE = re.compile(r"\x02([0-9]+)\x03")
_HTML_TAG_ATTRIBUTES = r"""(?:\s+[^\s"'<>/=]+(?:\s*=\s*(?:"[^"]*"|'[^']*'|[^\s"'=<>`]+))?)*\s*"""
_HTML_TAG = rf"""<(?P<closing>/)?(?P<tag>[A-Za-z][^\s/"'<>@=]*){_HTML_TAG_ATTRIBUTES}(?P<self_closing>/)?>"""
_RAW_INLINE_HTML = (
    rf"(?s)({_HTML_TAG}|<!--.*?-->|<\?.*?\?>|<!\[CDATA\[.*?\]\]>)"
)
_PROTECTED_HTML_ELEMENTS = frozenset({"a", "code", "pre"})


def slugify(value: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9\s/-]", "", value).strip().lower()
    cleaned = cleaned.replace("\\", "/")
    parts = [re.sub(r"\s+", "-", part.strip()) for part in cleaned.split("/") if part.strip()]
    return "/".join(parts)


def normalize_lookup(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", value.lower())


def title_from_slug(value: str) -> str:
    tail = value.split("/")[-1]
    words = tail.replace("-", " ").strip()
    return words.title() if words else value


def parse_frontmatter(raw_text: str) -> tuple[dict[str, Any], str]:
    normalized = raw_text.replace("\r\n", "\n")
    match = FRONTMATTER_PATTERN.match(normalized)
    if not match:
        return {}, normalized

    parse = yaml.safe_load
    metadata = load_yaml_text(match.group(1), parse=parse) or {}
    body = normalized[match.end() :]
    return metadata, body


def legacy_obsidian_projection_targets(markdown_text: str) -> list[str]:
    """Retain the serialized page projection used to prove committed rows."""
    targets: list[str] = []
    for raw_target in OBSIDIAN_LINK_PATTERN.findall(markdown_text):
        link_target = raw_target.split("|", 1)[0].split("#", 1)[0].strip()
        if link_target:
            targets.append(link_target)
    return targets


class _ObsidianLinkProcessor(InlineProcessor):
    ANCESTOR_EXCLUDES = ("a", "code", "pre")

    def __init__(self, campaign_slug, alias_index, raw_targets, resolved_links, *, highlight_unavailable_links):
        super().__init__(OBSIDIAN_LINK_PATTERN.pattern)
        self.campaign_slug = campaign_slug
        self.alias_index = alias_index
        self.raw_targets = raw_targets
        self.resolved_links = resolved_links
        self.highlight_unavailable_links = highlight_unavailable_links

    def handleMatch(self, match, data):
        inline_stash = self.md.treeprocessors["inline"].stashed_nodes

        def restore_html_marker(placeholder):
            value = inline_stash.get(placeholder[1])
            if isinstance(value, str) and HTML_PLACEHOLDER_RE.fullmatch(value):
                return value
            if isinstance(value, str) and _MARKDOWN_ESCAPE.fullmatch(value):
                return value
            return placeholder[0]

        # Raw HTML in a wikilink label used to be shown as text. Recover its
        # source before escaping the label, leaving ordinary code tokens intact.
        raw = INLINE_PLACEHOLDER_RE.sub(restore_html_marker, match.group(1))
        raw_target = HTML_PLACEHOLDER_RE.sub(
            lambda placeholder: self.md.htmlStash.rawHtmlBlocks[int(placeholder[1])], raw,
        ).strip()
        target, _, alias = raw_target.partition("|")
        target_core, _, heading = target.partition("#")

        def code_target_text(placeholder):
            value = inline_stash.get(placeholder[1])
            if isinstance(value, Element) and value.tag == "code":
                return unescape(value.text or "")
            return placeholder[0]

        # Code in the target contributes its text to lookup. The display
        # keeps the Markdown node so the same text can still render as code.
        core = INLINE_PLACEHOLDER_RE.sub(code_target_text, target_core)
        core = _MARKDOWN_ESCAPE.sub(lambda marker: chr(int(marker[1])), core).strip()
        if self.raw_targets is not None and core:
            self.raw_targets.append(core)
        if self.alias_index is None:
            return AtomicString(match.group(0)), match.start(), match.end()
        slug = resolve_link_target(core, self.alias_index)
        if slug:
            campaign_path = quote(self.campaign_slug, safe="")
            node = Element("a", href=f"/campaigns/{campaign_path}/pages/{quote(slug, safe='/')}")
            if self.resolved_links is not None:
                self.resolved_links.append(slug)
        else:
            node = Element("span")
            if self.highlight_unavailable_links:
                node.set("class", "broken-link")
        node.text = escape(alias.strip() or heading.strip() or target_core.strip(), quote=False)
        return node, match.start(), match.end()


class _WikiRawHtmlProcessor(HtmlInlineProcessor):
    def handleMatch(self, match, data):
        name = (match["tag"] or "").lower()
        if name not in _PROTECTED_HTML_ELEMENTS or match["closing"] or match["self_closing"]:
            return super().handleMatch(match, data)

        # Walk complete tokens so a child tag's quoted attributes and comments
        # cannot close the protected element. Preserve nested code as one span.
        depth = 1
        end = len(data)
        for token in self.getCompiledRegExp().finditer(data, match.end()):
            if (token["tag"] or "").lower() != name or token["self_closing"]:
                continue
            depth += -1 if token["closing"] else 1
            if depth == 0:
                end = token.end()
                break
        raw = self.backslash_unescape(self.unescape(data[match.start():end]))
        return self.md.htmlStash.store(raw), match.start(), end


class _ObsidianLinks(Extension):
    def __init__(self, campaign_slug, alias_index, raw_targets, resolved_links, *, highlight_unavailable_links):
        super().__init__()
        self.processor = _ObsidianLinkProcessor(
            campaign_slug, alias_index, raw_targets, resolved_links,
            highlight_unavailable_links=highlight_unavailable_links,
        )

    def extendMarkdown(self, md):
        # Markdown has already recognized code, escapes, ordinary links and
        # images. Stash complete raw HTML tokens before scanning for links.
        # Autolinks run later so URLs inside wikilink labels stay literal.
        self.processor.md = md
        md.inlinePatterns.register(
            _WikiRawHtmlProcessor(_RAW_INLINE_HTML, md),
            "raw-html-before-wikilinks", 123,
        )
        md.inlinePatterns.register(self.processor, "obsidian-link", 121)


class _WikiTableProcessor(TableProcessor):
    def _split(self, row):
        # Hide wikilink pipes from table splitting without changing any cell
        # text. Markdown's normal inline parser owns the eventual link.
        masked = _WIKILINK_TABLE_PATTERN.sub(lambda match: match[0].replace("|", " "), row)
        cells = super()._split(masked)
        if masked == row:
            return cells
        start = 0
        original_cells = []
        for cell in cells:
            end = start + len(cell)
            original_cells.append(row[start:end])
            start = end + 1
        return original_cells


class _WikiTables(TableExtension):
    def extendMarkdown(self, md):
        super().extendMarkdown(md)
        md.parser.blockprocessors.register(_WikiTableProcessor(md.parser, self.getConfigs()), "table", 75)


def wiki_markdown_renderer(
    campaign_slug, alias_index, *, raw_targets=None, resolved_links=None, highlight_unavailable_links=True,
):
    return markdown.Markdown(extensions=[
        *WIKI_MARKDOWN_EXTENSIONS,
        _WikiTables(),
        _ObsidianLinks(
            campaign_slug, alias_index, raw_targets, resolved_links,
            highlight_unavailable_links=highlight_unavailable_links,
        ),
    ])


def _classify_obsidian_targets(markdown_text):
    targets: list[str] = []
    wiki_markdown_renderer("", None, raw_targets=targets).convert(markdown_text)
    return tuple(targets)


# A large campaign can traverse several hundred short bodies between the
# authoring and sheet reads. Keep the exact-body cache bounded across that scan.
_small_obsidian_targets = lru_cache(maxsize=512)(_classify_obsidian_targets)


def extract_obsidian_targets(markdown_text: str) -> list[str]:
    if "[[" not in markdown_text:
        return []
    classify = _small_obsidian_targets if len(markdown_text) <= 32_768 else _classify_obsidian_targets
    return list(classify(markdown_text))


def normalize_campaign_markdown_hrefs(html: str, campaign_slug: str, *, prefer_flask: bool = False) -> str:
    """Apply retained link aliases to anchor destinations in sanitized HTML."""
    campaign_path = f"/campaigns/{quote(campaign_slug, safe='')}/"

    def rewrite(match):
        href = match[2]
        if href.startswith("/campaigns/{campaign_slug}/"):
            href = campaign_path + href.removeprefix("/campaigns/{campaign_slug}/")
        elif prefer_flask and href.startswith("/app-next/campaigns/{campaign_slug}/"):
            href = campaign_path + href.removeprefix("/app-next/campaigns/{campaign_slug}/")
        elif prefer_flask and href.startswith(("/app-next" + campaign_path + "pages/",
                                                "/app-next" + campaign_path + "sections/")):
            href = href.removeprefix("/app-next")
        return match[1] + href + match[3]

    return _ANCHOR_HREF_PATTERN.sub(rewrite, html)


@dataclass(slots=True)
class Repository:
    campaigns: dict[str, Campaign]
    page_store: Any
    input_specs: tuple[tuple[Path, Path], ...] = ()
    config_specs: tuple[CampaignConfig, ...] = ()

    @classmethod
    def load(cls, campaigns_dir: Path, page_store: Any) -> "Repository":
        from .committed_publication import active
        if active():
            from .repository_store import RepositoryStore
            return RepositoryStore(campaigns_dir, page_store=page_store, reload_enabled=False, scan_interval_seconds=0).refresh_from_database()
        campaigns: dict[str, Campaign] = {}
        input_specs: list[tuple[Path, Path]] = []
        config_specs: list[CampaignConfig] = []

        for config_path in sorted(campaigns_dir.glob("*/campaign.yaml")):
            spec = load_campaign_config(config_path)
            config_specs.append(spec)
            campaign = load_campaign(config_path, page_store, config_spec=spec)
            input_specs.append((config_path, Path(campaign.player_content_dir)))
            campaigns[campaign.slug] = campaign

        for campaign in campaigns.values():
            resolve_campaign_links(campaign)

        return cls(
            campaigns=campaigns,
            page_store=page_store,
            input_specs=tuple(input_specs),
            config_specs=tuple(config_specs),
        )

    def get_campaign(self, slug: str) -> Campaign | None:
        return self.campaigns.get(slug)

    def visible_pages(self, campaign_slug: str) -> list[Page]:
        campaign = self.get_campaign(campaign_slug)
        if not campaign:
            return []
        return campaign.visible_pages()

    def get_page(self, campaign_slug: str, page_slug: str) -> Page | None:
        campaign = self.get_campaign(campaign_slug)
        if not campaign:
            return None

        return campaign.get_visible_page(page_slug)

    def get_page_redirect(self, campaign_slug: str, page_slug: str) -> str | None:
        campaign = self.get_campaign(campaign_slug)
        if not campaign:
            return None

        target_slug = campaign.page_redirects.get(slugify(page_slug))
        if not target_slug:
            return None
        target_page = campaign.get_visible_page(target_slug)
        return target_page.route_slug if target_page is not None else None

    def get_page_body_html(self, campaign_slug: str, page_slug: str) -> str | None:
        campaign = self.get_campaign(campaign_slug)
        if not campaign:
            return None

        page = campaign.get_visible_page(page_slug)
        if page is None:
            return None

        from .committed_publication import CommittedSourceConflict
        try:
            return render_page_content(campaign, page, self.page_store)
        except CommittedSourceConflict:
            return None

    def get_section_pages(self, campaign_slug: str, section_slug: str) -> list[Page]:
        campaign = self.get_campaign(campaign_slug)
        if not campaign:
            return []
        return [
            page for page in campaign.visible_pages() if slugify(page.section) == section_slug
        ]

    def search_pages(self, campaign_slug: str, query: str) -> list[Page]:
        campaign = self.get_campaign(campaign_slug)
        if not campaign:
            return []

        from .committed_publication import active, config, current, page_rows, read_snapshot
        if active():
            @read_snapshot
            def committed_search():
                settings_source, settings = config(campaign_slug)
                normalized = query.strip().lower()
                matching = []
                for row in page_rows(campaign_slug):
                    if normalized and normalized not in row["searchable_text"]:
                        continue
                    cached = campaign.pages.get(row["route_slug"])
                    if (cached is None or cached.source_path != f"db://{campaign_slug}/{row['page_ref']}" or
                            cached.committed_config_revision != settings_source["revision"]):
                        continue
                    source = current(campaign_slug, "page", row["page_ref"])
                    if source is None or cached.committed_revision != source["revision"]:
                        continue
                    if not row["published"] or row["reveal_after_session"] > int(settings.get("current_session", 0)):
                        continue
                    if cached.is_deprecated_wiki_overview:
                        continue
                    matching.append(cached)
                return sorted(matching, key=page_sort_key)
            return committed_search()

        normalized_query = query.strip().lower()
        if not normalized_query:
            return campaign.visible_pages()

        matching_slugs = set(self.page_store.search_route_slugs(campaign_slug, normalized_query))
        results = [
            page
            for page in campaign.visible_pages()
            if page.route_slug in matching_slugs
        ]
        return sorted(results, key=page_sort_key)

    def get_latest_session_summary_page(self, campaign_slug: str) -> Page | None:
        campaign = self.get_campaign(campaign_slug)
        if not campaign:
            return None
        candidates = [page for page in campaign.visible_pages() if is_session_summary_page(page)]
        if not candidates:
            return None
        return max(candidates, key=session_summary_sort_key)

    def get_backlinks(self, campaign_slug: str, page_slug: str) -> list[Page]:
        campaign = self.get_campaign(campaign_slug)
        page = self.get_page(campaign_slug, page_slug)
        if not campaign or not page:
            return []
        return campaign.visible_backlinks_for(page)

@dataclass(frozen=True, slots=True)
class CampaignConfig:
    config_path: Path
    config: dict[str, Any]
    content_root: Path
    slug: str
    witnesses: tuple


def load_campaign_config(config_path: Path) -> CampaignConfig:
    # Local import avoids a cycle with the independent page normalization owner.
    from .campaign_page_refresh import ancestor_witnesses, validate_witnesses

    from .committed_publication import active, config as committed_config
    if active():
        _, config = committed_config(config_path.parent.name)
        return CampaignConfig(config_path, config, config_path.parent / config.get("player_content_dir", "content"), config["slug"], ())
    witnesses = ancestor_witnesses(config_path)
    config = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
    content_root = config_path.parent / config.get("player_content_dir", "content")
    slug = config.get("slug", slugify(config["title"]))
    validate_witnesses(witnesses, reason="config")
    return CampaignConfig(config_path, config, content_root, slug, witnesses)


def load_campaign(config_path: Path, page_store: Any, *, config_spec: CampaignConfig | None = None,
                  page_snapshot: list[Page] | None = None) -> Campaign:
    from .committed_publication import active
    if active():
        config_spec = load_campaign_config(config_path)
        page_snapshot = page_store.list_pages(config_spec.slug)
    spec = config_spec if config_spec is not None else load_campaign_config(config_path)
    return hydrate_campaign(config_path, spec, page_snapshot, page_store=page_store)


def hydrate_campaign(config_path: Path, spec: CampaignConfig, page_snapshot: list[Page] | None, *, page_store=None) -> Campaign:
    """Hydrate validated settings/pages without choosing a database or source view."""
    config = spec.config
    content_root = spec.content_root
    assets_root = config_path.parent / config.get("asset_dir", "assets")

    campaign = Campaign(
        title=config["title"],
        slug=config.get("slug", slugify(config["title"])),
        summary=config.get("summary", ""),
        system=normalize_system_code(config.get("system", "")),
        current_session=int(config.get("current_session", 0)),
        source_wiki_root=config.get("source_wiki_root", ""),
        player_content_dir=str(content_root),
        assets_dir=str(assets_root),
        systems_library_slug=default_systems_library_slug(config.get("systems_library", "")),
        systems_source_defaults=list(config.get("systems_sources") or []),
    )

    if page_snapshot is None:
        page_store.ensure_campaign_seeded(campaign.slug, content_root)
        page_snapshot = page_store.list_pages(campaign.slug)
    for page in page_snapshot:
        if page.route_slug in campaign.pages:
            raise ValueError(f"Duplicate page slug '{page.route_slug}' in campaign '{campaign.slug}'")
        campaign.pages[page.route_slug] = page

    return campaign


def build_page_from_content(
    *,
    source_path: str,
    default_slug: str,
    metadata: dict[str, Any],
    body_markdown: str,
    raw_link_targets: list[str] | None = None,
    content_loaded: bool = False,
) -> Page:
    title = metadata.get("title") or title_from_slug(default_slug)
    aliases = metadata.get("aliases") or []
    if isinstance(aliases, str):
        aliases = [aliases]
    redirect_from = metadata.get("redirect_from") or []
    if isinstance(redirect_from, str):
        redirect_from = [redirect_from]

    default_parts = Path(default_slug).parts
    if default_parts:
        default_section = default_parts[0].replace("-", " ").title()
    else:
        default_section = "Pages"

    route_slug = slugify(metadata.get("slug", default_slug))
    raw_display_order = metadata.get("display_order")
    display_order = 10_000 if raw_display_order in (None, "") else int(raw_display_order)

    return Page(
        title=title,
        route_slug=route_slug,
        source_path=source_path,
        body_markdown=body_markdown if content_loaded else "",
        section=metadata.get("section", default_section),
        subsection=metadata.get("subsection", "").strip(),
        page_type=metadata.get("type", "page"),
        display_order=display_order,
        published=bool(metadata.get("published", True)),
        aliases=list(aliases),
        summary=metadata.get("summary", "").strip(),
        image_path=metadata.get("image", "").strip(),
        image_alt=metadata.get("image_alt", "").strip(),
        image_caption=metadata.get("image_caption", "").strip(),
        reveal_after_session=int(metadata.get("reveal_after_session", 0) or 0),
        source_ref=metadata.get("source_ref", "").strip(),
        redirect_from=[str(value).strip() for value in redirect_from if str(value).strip()],
        raw_link_targets=list(extract_obsidian_targets(body_markdown) if raw_link_targets is None else raw_link_targets),
        content_loaded=content_loaded,
    )


def build_alias_index(campaign: Campaign) -> WikiLinkIndex:
    candidates: defaultdict[str, set[str]] = defaultdict(set)
    visible_pages = campaign.visible_pages()
    for page in visible_pages:
        keys = {page.route_slug, page.title, *page.aliases}
        for key in keys:
            normalized = normalize_lookup(key)
            if normalized:
                candidates[normalized].add(page.route_slug)
    return WikiLinkIndex(
        canonical_routes=frozenset(page.route_slug for page in visible_pages),
        unique_targets={key: next(iter(targets)) for key, targets in candidates.items() if len(targets) == 1},
    )


def resolve_link_target(target_core: str, alias_index: WikiLinkIndex) -> str | None:
    """Resolve a parsed target, including any escaped delimiters in its name."""
    if target_core in alias_index.canonical_routes:
        return target_core
    return alias_index.unique_targets.get(normalize_lookup(target_core))


def resolve_link_targets(targets: list[str], alias_index: WikiLinkIndex) -> list[str]:
    resolved_links: list[str] = []
    for target in targets:
        page_slug = resolve_link_target(target, alias_index)
        if page_slug:
            resolved_links.append(page_slug)
    return resolved_links


def build_page_redirect_index(campaign: Campaign) -> dict[str, str]:
    redirects: dict[str, str] = {}
    visible_pages = campaign.visible_pages()
    visible_route_slugs = {page.route_slug for page in visible_pages}

    for page in visible_pages:
        for raw_redirect in page.redirect_from:
            redirect_slug = slugify(raw_redirect)
            if (
                not redirect_slug
                or redirect_slug == page.route_slug
                or redirect_slug in visible_route_slugs
            ):
                continue
            existing_target = redirects.get(redirect_slug)
            if existing_target is not None and existing_target != page.route_slug:
                raise ValueError(
                    f"Duplicate page redirect '{redirect_slug}' in campaign '{campaign.slug}'"
                )
            redirects[redirect_slug] = page.route_slug

    return redirects


def resolve_campaign_links(campaign: Campaign) -> None:
    alias_index = build_alias_index(campaign)
    campaign.alias_index = alias_index
    campaign.page_redirects = build_page_redirect_index(campaign)
    backlinks: defaultdict[str, set[str]] = defaultdict(set)

    for page in campaign.pages.values():
        page.body_markdown = ""
        page.body_html = ""
        page.content_loaded = False
        page.html_loaded = False
        page.resolved_links = []
        page.backlinks = []

    for page in campaign.visible_pages():
        resolved_links = resolve_link_targets(page.raw_link_targets, alias_index)
        page.resolved_links = resolved_links
        for target_slug in resolved_links:
            backlinks[target_slug].add(page.route_slug)

    for route_slug, incoming_links in backlinks.items():
        if route_slug in campaign.pages:
            campaign.pages[route_slug].backlinks = sorted(incoming_links)


def load_page_content(campaign: Campaign, page: Page, page_store: Any) -> str:
    from .character_source_reads import phase_of, SourceReadConflict
    phase = phase_of(page_store)
    if phase is not None:
        if campaign.slug != phase.owner.campaign_slug or not page.source_path.startswith(f"db://{campaign.slug}/"):
            raise SourceReadConflict("Page belongs to another source view.")
        ref = page.source_path[len(f"db://{campaign.slug}/"):]
        record = page_store.get_page_record(campaign.slug, ref, include_body=True)
        settings = phase.fact("config")
        if (record is None or page.committed_revision != record.page.committed_revision
                or page.committed_config_revision != settings[0]["revision"]
                or record.page.route_slug != page.route_slug or not record.page.published
                or record.page.reveal_after_session > int(settings[1].get("current_session", 0))
                or page.is_deprecated_wiki_overview):
            raise SourceReadConflict("Page changed or is not visible in this source view.")
        return record.body_markdown
    from .committed_publication import active, config, current, page_row, read_snapshot, CommittedSourceConflict
    if active():
        @read_snapshot
        def committed_body():
            if not page.source_path.startswith(f"db://{campaign.slug}/"):
                raise CommittedSourceConflict("Page identity is unavailable.")
            ref = page.source_path[len(f"db://{campaign.slug}/"):]
            settings_source, settings = config(campaign.slug)
            source = current(campaign.slug, "page", ref)
            row = page_row(campaign.slug, ref)
            if (source is None or row is None or
                    page.committed_revision != source["revision"] or
                    page.committed_config_revision != settings_source["revision"] or
                    row["route_slug"] != page.route_slug or
                    not row["published"] or
                    row["reveal_after_session"] > int(settings.get("current_session", 0)) or
                    page.is_deprecated_wiki_overview):
                raise CommittedSourceConflict("Page changed or is not visible.")
            return str(row["body_markdown"] or "")
        return committed_body()
    if page.content_loaded:
        return page.body_markdown

    body = page_store.get_page_body_markdown(campaign.slug, page.route_slug)
    if body is None:
        body = ""
    page.body_markdown = body
    page.content_loaded = True
    return body


def render_page_content(campaign: Campaign, page: Page, page_store: Any) -> str:
    from .committed_publication import active
    from .character_source_reads import phase_of
    if page.html_loaded and phase_of(page_store) is None and not active():
        return page.body_html

    body = load_page_content(campaign, page, page_store)
    resolved_links: list[str] = []
    page.body_html = render_campaign_page_markdown(
        campaign, body, resolved_links=resolved_links, highlight_unavailable_links=False,
    )
    page.resolved_links = resolved_links
    page.html_loaded = True
    return page.body_html


def render_campaign_page_markdown(
    campaign: Campaign, body: str, *, resolved_links: list[str] | None = None,
    highlight_unavailable_links: bool = True,
) -> str:
    """Render already selected page Markdown with normal campaign link and HTML rules."""
    renderer = wiki_markdown_renderer(
        campaign.slug, campaign.alias_index, resolved_links=resolved_links,
        highlight_unavailable_links=highlight_unavailable_links,
    )
    return normalize_campaign_markdown_hrefs(sanitize_rich_html(renderer.convert(body)), campaign.slug)
