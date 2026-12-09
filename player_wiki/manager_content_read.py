"""Selected read projections for the manager content documents."""

from types import SimpleNamespace

from flask import abort, current_app, request

from .auth import (
    clear_campaign_visibility_cache, get_repository_store, has_current_request_read_identity, native_current_read_authority,
)
from .campaign_content_service import build_campaign_page_file_record
from .campaign_dm_content_service import CampaignDMContentService
from .campaign_dm_content_store import CampaignDMContentStore
from .campaign_page_store import CampaignPageStore
from .campaign_session_service import CampaignSessionService
from .campaign_session_store import CampaignSessionStore
from .campaign_wiki_safety import build_dm_player_wiki_removal_safety_index
from .character_repository import CharacterRepository
from .committed_publication import dm_content_form_read, manager_edit_recovery_request
from .models import page_sort_key
from .repository import extract_obsidian_targets
from .repository_store import (
    manager_campaign_read, manager_content_page_rows, owns_manager_content_document, owns_manager_edit_recovery,
)
from ._native_read_policy import _capture_function_recipe, _function_recipe_matches


_PAGE_READS = tuple((name, _capture_function_recipe(vars(CampaignPageStore)[name])) for name in (
    "list_page_records", "get_page_record", "_map_record",
))
_REMOVAL_BUILDER = build_dm_player_wiki_removal_safety_index
_REMOVAL_CODE = _REMOVAL_BUILDER.__code__
_REMOVAL_DEFAULTS = _REMOVAL_BUILDER.__kwdefaults__.copy()
_CARD_FIELDS = (
    "title", "section", "subsection", "page_type", "summary", "source_ref", "display_order", "reveal_after_session",
)
_PROVIDERS = {
    kind: tuple((name, _capture_function_recipe(vars(kind)[name])) for name in names)
    for kind, names in (
        (CharacterRepository, ("list_character_page_reference_records",)),
        (CampaignSessionService, ("list_article_provenance", "count_staged_articles")),
        (CampaignSessionStore, ("list_article_provenance", "count_staged_articles")),
        (CampaignDMContentService, ("list_statblocks", "list_condition_definitions", "count_statblocks", "count_condition_definitions")),
        (CampaignDMContentStore, ("list_statblocks", "list_condition_definitions", "count_statblocks",
                                 "count_condition_definitions", "_map_statblock", "_map_condition_definition")),
    )
}


def _stock_provider(receiver, kind):
    return (type(receiver) is kind and not {"__getattr__", "__getattribute__"} & vars(kind).keys()
            and all(name not in vars(receiver) and _function_recipe_matches(recipe, vars(kind).get(name))
                    for name, recipe in _PROVIDERS[kind]))


def wiki_removal_providers():
    extensions = current_app.extensions
    service = extensions.get("campaign_session_service")
    return (_stock_provider(extensions.get("character_repository"), CharacterRepository)
            and _stock_provider(service, CampaignSessionService) and _stock_provider(service.store, CampaignSessionStore))


def dm_content_summary_providers():
    from .systems_access import native_systems_document_catalog

    extensions = current_app.extensions
    session = extensions.get("campaign_session_service")
    content = extensions.get("campaign_dm_content_service")
    systems = extensions.get("systems_service")
    return (_stock_provider(session, CampaignSessionService) and _stock_provider(session.store, CampaignSessionStore)
            and _stock_provider(content, CampaignDMContentService) and _stock_provider(content.store, CampaignDMContentStore)
            and native_systems_document_catalog(systems) and systems.repository_store is get_repository_store())


def manager_content_document(view, *, qualified, identity_denied=None):
    # The stock app supplies this only for the named document registrations.
    # Preserve configured dispatchers before entering an owned transaction.
    body = getattr(view, "__wrapped__", view)
    body_code, view_code = body.__code__, view.__code__

    def native_dispatch():
        return (not current_app.url_default_functions and current_app.view_functions.get(request.endpoint) is wrapped
                and view.__code__ is view_code and getattr(view, "__wrapped__", view) is body
                and body.__code__ is body_code and native_current_read_authority() and qualified())

    wrapped = manager_campaign_read(view, qualified=native_dispatch, identity_denied=identity_denied)
    return wrapped


def native_manager_page_store(store):
    return (type(store) is CampaignPageStore and store is get_repository_store().page_store
            and all(name not in vars(store) and _function_recipe_matches(recipe, vars(CampaignPageStore).get(name))
                    for name, recipe in _PAGE_READS))


def native_wiki_removal_builder(builder):
    if builder is not _REMOVAL_BUILDER or builder.__code__ is not _REMOVAL_CODE:
        return False
    defaults = builder.__kwdefaults__
    return (type(defaults) is dict and len(defaults) == len(_REMOVAL_DEFAULTS)
            and all(key in defaults and defaults[key] is value for key, value in _REMOVAL_DEFAULTS.items()))


def manager_content_active(campaign_slug):
    return owns_manager_content_document(current_app.extensions.get("repository_store"), campaign_slug)


def manager_edit_recovery_active(campaign_slug):
    return owns_manager_edit_recovery(current_app.extensions.get("repository_store"), campaign_slug)


def manager_edit_recovery_document(view, *, qualified):
    def checked_view(campaign_slug, **kwargs):
        if not manager_edit_recovery_active(campaign_slug):
            # Configured rendering and unpinned reads still need current
            # authority before they receive the submitted or saved fields.
            if not has_current_request_read_identity():
                abort(403)
            clear_campaign_visibility_cache(campaign_slug)
        return view(campaign_slug, **kwargs)

    read = manager_campaign_read(checked_view)

    def recover(campaign_slug, **kwargs):
        with dm_content_form_read(campaign_slug, recovery=True):
            if manager_edit_recovery_request(campaign_slug):
                if (not current_app.url_default_functions and native_current_read_authority() and qualified()):
                    return read(campaign_slug=campaign_slug, **kwargs)
                return checked_view(campaign_slug, **kwargs)
        return view(campaign_slug, **kwargs)

    return recover


def manager_wiki_page_count(campaign):
    rows = manager_content_page_rows(current_app.extensions.get("repository_store"), campaign.slug)
    return len(rows) if rows is not None else len(campaign.pages)


def manager_wiki_catalog(campaign, store):
    rows = manager_content_page_rows(current_app.extensions.get("repository_store"), campaign.slug)
    if rows is None or not native_manager_page_store(store):
        return None
    cards = [
        SimpleNamespace(page_ref=row["page_ref"], relative_path=f'{row["page_ref"]}.md',
                        updated_at=row["updated_at"], row=row,
                        page=SimpleNamespace(**{field: row[field] for field in _CARD_FIELDS}))
        for row in rows
    ]
    return sorted(cards, key=lambda record: (*page_sort_key(record.page), record.relative_path))


def materialize_manager_wiki_cards(campaign, store, cards):
    return [build_campaign_page_file_record(campaign, store._map_record(card.row, include_body=False)) for card in cards]


def manager_wiki_files(campaign, store):
    cards = manager_wiki_catalog(campaign, store)
    return materialize_manager_wiki_cards(campaign, store, cards) if cards is not None else None


def manager_wiki_source_links(campaign):
    rows = manager_content_page_rows(current_app.extensions.get("repository_store"), campaign.slug)
    if rows is None:
        return None
    return ((row["page_ref"], row["title"], extract_obsidian_targets(row["body_markdown"]))
            for row in rows if "[[" in row["body_markdown"])
