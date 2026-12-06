"""Native selected-article reads for the draft queue, prefill, and image routes."""

from flask import g

from ._native_read_policy import _capture_function_recipe, _function_recipe_matches
from .campaign_session_service import CampaignSessionService
from .campaign_session_store import CampaignSessionStore
from .committed_publication import _snapshot_connection_supported, read_snapshot
from .db import _InstrumentedConnection, get_db


_NATIVE_ARTICLE_READS = tuple(
    (kind, tuple((name, _capture_function_recipe(vars(kind)[name])) for name in names))
    for kind, names in (
        (CampaignSessionService, ("get_article", "get_article_image", "get_active_session", "list_articles",
                                  "list_article_images", "list_article_image_labels")),
        (CampaignSessionStore, ("get_article", "get_article_image", "get_active_session", "list_articles",
                                "list_article_images", "list_article_image_labels", "list_staged_article_headers",
                                "get_article_image_audience", "_map_article", "_map_article_image", "_map_session")),
    )
)


def native_session_article_connection(service):
    if (type(service) is not CampaignSessionService or "store" in vars(CampaignSessionService)
            or not all(
                type(receiver) is kind and not {"__getattr__", "__getattribute__"} & vars(kind).keys()
                and all(name not in vars(receiver) and _function_recipe_matches(recipe, vars(kind).get(name))
                        for name, recipe in recipes)
                for receiver, (kind, recipes) in zip((service, vars(service).get("store")), _NATIVE_ARTICLE_READS)
            )):
        return None
    connection = get_db()
    return connection if type(connection) is _InstrumentedConnection and _snapshot_connection_supported(connection) else None


@read_snapshot
def read_selected_staged_articles(service, campaign_slug, article_ids, *, connection):
    articles = service.list_articles(campaign_slug, statuses=("staged",), article_ids=list(article_ids))
    return articles, service.list_article_images([article.id for article in articles])


@read_snapshot
def read_article_prefill(service, campaign_slug, article_id, *, connection):
    article = service.get_article(campaign_slug, article_id)
    labels = service.list_article_image_labels([article.id]).get(article.id) if article is not None else None
    return article, labels


@read_snapshot
def read_authorized_article_image(service, campaign_slug, article_id, resolve_manager_access, *, connection):
    original_visibility = g.pop("campaign_visibility_cache", None)
    try:
        can_manage = resolve_manager_access(campaign_slug)
        if can_manage is None:
            return None
        audience = service.store.get_article_image_audience(campaign_slug, article_id)
        if audience is None:
            return None
        if not can_manage:
            if audience["status"] != "revealed":
                return None
            active_session = service.get_active_session(campaign_slug)
            if active_session is None or audience["revealed_in_session_id"] != active_session.id:
                return None
        return service.store.get_article_image(article_id)
    finally:
        g.pop("campaign_visibility_cache", None)
        if original_visibility is not None:
            g.campaign_visibility_cache = original_visibility
