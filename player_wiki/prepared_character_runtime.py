"""Opt-in prepared reads, current campaign facts and request closing checks.

No source reconstruction runs here. Writers/worker own preparation. The normal
route decorators still decide access and every write keeps its existing owner.
"""
from __future__ import annotations
from .play_navigation import is_play_character_request

from dataclasses import dataclass
from datetime import datetime, timezone
from flask import abort, current_app, g, has_request_context, make_response, request, session

from .prepared_character_signing import producer_identity_available


def participating_native_roster_request(campaign, character=None):
    """Admit optional Inventory chooser facts, never its native selected pane.

    Keep this separate from participating_request: Inventory still obtains its
    campaign facts, permissions and complete selected model on the native path.
    """
    if (not has_request_context()
            or not current_app.config.get("PREPARED_CHARACTER_READS")
            or not getattr(g, "prepared_native_admitted", False)
            or not is_play_character_request()
            or "combatant" in request.args
            or request.method not in {"GET", "HEAD"}
            or request.args.get("page", "").strip().lower() != "inventory"
            or request.args.get("manage") == "1"
            or request.args.get("refresh_after_rest") == "1"
            or request.values.get("confirm_rest", "").strip()
            or campaign not in current_app.config.get("PREPARED_CHARACTER_CAMPAIGNS", ())):
        return False
    configured = current_app.config.get("PREPARED_CHARACTER_SLUGS", ())
    character = character or request.args.get("character")
    return bool(configured and (not character or character in configured)
                and producer_identity_available())


def participating_request(campaign, character=None):
    if is_play_character_request() and (
        "combatant" in request.args or request.args.get("refresh_after_rest") == "1"
    ):
        # Show the committed rest through the normal fresh read while its
        # prepared projection is being rebuilt. Play still checks access.
        return False
    if not has_request_context() or not current_app.config.get("PREPARED_CHARACTER_READS"):
        return False
    if not getattr(g, "prepared_native_admitted", False):
        return False
    if request.method not in {"GET", "HEAD"} or request.args.get("manage") == "1":
        return False
    confirm_rest = request.values.get("confirm_rest", "").strip().lower()
    if confirm_rest and confirm_rest != "long":
        return False
    campaigns = current_app.config.get("PREPARED_CHARACTER_CAMPAIGNS", ())
    if not campaigns or campaign not in campaigns:
        return False
    if request.endpoint == "character_read_view":
        page = request.values.get("page", "").strip().lower() or "quick"
        if page == "inventory" and (confirm_rest
                or campaign in getattr(g, "prepared_inventory_native_campaigns", ())):
            return False
        if page == "equipment" and (confirm_rest
                or request.values.get("mode", "").strip().lower() not in {"", "read"}
                or campaign in getattr(g, "prepared_equipment_native_campaigns", ())):
            return False
        if page not in {"quick", "features", "spellcasting", "issues", "notes", "inventory", "equipment"}:
            return False
        character = character or (request.view_args or {}).get("character_slug")
    elif is_play_character_request():
        page = request.args.get("page", "").strip().lower() or "overview"
        if (page == "equipment"
                and campaign in getattr(g, "prepared_equipment_native_campaigns", ())):
            return False
        if (page == "inventory"
                and campaign in getattr(g, "prepared_inventory_native_campaigns", ())):
            return False
        if page == "inventory" and confirm_rest:
            return False
        if page not in {"overview", "features", "spells", "resources", "issues", "notes", "equipment", "inventory"}:
            return False
        character = character or request.args.get("character")
    elif request.endpoint == "api.character_rest_preview":
        if (request.view_args or {}).get("rest_type") != "long":
            return False
        character = character or (request.view_args or {}).get("character_slug")
    else:
        return False
    characters = current_app.config.get("PREPARED_CHARACTER_SLUGS", ())
    if not characters:
        return False
    if character:
        return character in characters
    # An unselected Session chooser must remain legacy if it can include an
    # account's character outside this deliberately bounded first slice.
    from .auth import get_current_user, get_auth_store, get_campaign_role
    user = get_current_user()
    if user is None:
        return False
    owned = get_auth_store().list_character_assignments_for_user(user.id, campaign_slug=campaign)
    if user.is_admin or get_campaign_role(campaign) == "dm":
        # A closed chooser has identity-only admission. Keep an implicit owned
        # selection outside this numerical slice on its ordinary native route.
        return (request.args.get("closed") == "1" or not owned
                or all(row.character_slug in characters for row in owned))
    return bool(owned) and all(row.character_slug in characters for row in owned)


_WRITE_ENDPOINTS = frozenset({
    "character_session_vitals", "character_session_spell_slots", "character_session_resource",
    "character_session_notes", "character_session_rest",
})


_CAMPAIGN_CONTEXT_ENDPOINTS = frozenset({
    "character_session_vitals", "character_session_spell_slots",
    "character_session_resource", "character_session_rest",
})


@dataclass(frozen=True, slots=True)
class PreparedMutationCampaign:
    """Current public campaign metadata, with no page graph or actor authority."""

    slug: str
    system: str
    title: str
    summary: str
    current_session: int


def mutation_campaign(campaign, character):
    """Reuse the same token-bound facts consumed by this write's decorators."""
    if not has_request_context() or request.endpoint not in _CAMPAIGN_CONTEXT_ENDPOINTS:
        return False, None
    if not participating_write_request(campaign, character):
        if campaign in getattr(g, "prepared_campaign_facts", {}):
            from .committed_publication import CommittedSourceConflict
            raise CommittedSourceConflict("Prepared campaign admission changed.")
        return False, None
    prepared, value = campaign_facts(campaign)
    if not prepared or value is None:
        return prepared, value
    if type(value) is not PreparedMutationCampaign or value.slug != campaign:
        from .committed_publication import CommittedSourceConflict
        raise CommittedSourceConflict("Prepared campaign context is invalid.")
    # This marker only suppresses optional loading-cover image discovery. It
    # grants no permission, writer admission, or postcommit freshness verdict.
    g.prepared_mutation_campaign = value
    return True, value


def participating_write_request(campaign, character=None):
    """Native opt-in target only; this admits facts, never an actor permission."""
    if (not has_request_context() or request.method != "POST"
            or request.endpoint not in _WRITE_ENDPOINTS
            or not getattr(g, "prepared_native_admitted", False)
            or not producer_identity_available()):
        return False
    args = request.view_args or {}
    if request.endpoint == "character_session_rest" and args.get("rest_type") != "long":
        return False
    character = character or args.get("character_slug")
    if args.get("campaign_slug") != campaign or args.get("character_slug") != character:
        return False
    from .prepared_character_writes import _configuration, _native_policies
    from .auth_store import UserAccount, CampaignMembership, SessionRecord, ApiTokenRecord
    if (_configuration(campaign, character) is None
            or not _native_policies(current_app.extensions.get("character_state_service"))):
        return False
    user, authenticated = getattr(g, "current_user", None), getattr(g, "authenticated_user", None)
    memberships = getattr(g, "current_memberships", None)
    if (type(user) is not UserAccount or type(authenticated) is not UserAccount
            or user.id != authenticated.id or type(memberships) is not list
            or any(type(row) is not CampaignMembership for row in memberships)):
        return False
    source = getattr(g, "current_auth_source", None)
    credential = (getattr(g, "current_session_record", None) if source == "browser_session"
                  else getattr(g, "current_api_token_record", None) if source == "api_token" else None)
    return ((source == "browser_session" and type(credential) is SessionRecord
             or source == "api_token" and type(credential) is ApiTokenRecord)
            and credential.user_id == user.id)


def _unavailable():
    response = make_response("Character preparation is pending or unavailable. Refresh after preparation finishes.", 503)
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["Retry-After"] = "2"
    return response


def campaign_facts(campaign):
    """Current prepared campaign prerequisites, never a cached authorization."""
    write = participating_write_request(campaign)
    if not write and not participating_request(campaign):
        return False, None
    from .db import get_db
    from .committed_publication import CommittedSourceConflict
    from .prepared_campaign_availability import read_summary, campaign_token
    from .repository_store import CampaignAccessFacts

    cache = getattr(g, "prepared_campaign_facts", None)
    if cache is None:
        cache = g.prepared_campaign_facts = {}
    optional = (not write and request.method in {"GET", "HEAD"}
                 and ((is_play_character_request()
                       and request.args.get("page", "").strip().lower() in {"equipment", "inventory"})
                      or (request.endpoint == "character_read_view"
                          and request.args.get("page", "").strip().lower() in {"inventory", "equipment"})))
    decline_marker = ("prepared_inventory_native_campaigns"
        if request.args.get("page", "").strip().lower() == "inventory"
        else "prepared_equipment_native_campaigns")

    def unavailable(message, *, initial=False):
        # Optional Equipment/Inventory may choose native facts before any fact for
        # this campaign was consumed. Keep that decision for the entire request,
        # including later auth checks and the reader, even if a worker publishes.
        if (initial and optional and campaign not in cache
                and not any(item[0] == campaign for item in getattr(g, "prepared_campaign_reads", ()))
                and not any(item[0] == campaign for item in getattr(g, "prepared_character_reads", ()))):
            declined = getattr(g, decline_marker, frozenset())
            setattr(g, decline_marker, declined | {campaign})
            return False, None
        # Other reads remain explicitly pending. Writes and already consumed
        # observations retain their original conflict/freshness semantics.
        if write:
            raise CommittedSourceConflict(message)
        abort(_unavailable())

    if not producer_identity_available():
        return unavailable("Prepared producer identity is unavailable.", initial=True)
    db = get_db()
    if campaign in cache:
        cached = cache[campaign]
        if (type(cached) is not tuple or len(cached) != 2
                or campaign_token(db, campaign, include_directory=write) != cached[0]):
            unavailable("Prepared campaign inputs changed during the request.")
        return True, cached[1]
    owned = not db.in_transaction
    if owned:
        db.execute("BEGIN")
    try:
        summary = read_summary(db, campaign, include_directory=write)
        token = campaign_token(db, campaign, include_directory=write)
        if summary is None or token is None:
            if write:
                # No positive fact was consumed. Preserve the original full
                # repository proof while a scoped POST is not prepared yet.
                return False, None
            exists = db.execute("""SELECT 1 FROM main.committed_source_current c
                JOIN main.committed_source_generations v USING(campaign_slug,object_kind,object_ref,revision)
                WHERE c.campaign_slug=? AND c.object_kind='config' AND c.object_ref=''
                  AND v.tombstone=0""", (campaign,)).fetchone()
            if exists is None:
                return True, None
            return unavailable("Prepared campaign availability is not current.", initial=True)
        if optional and (type(summary) is not dict or type(summary.get("exists")) is not bool):
            return unavailable("Prepared campaign availability is invalid.", initial=True)
        if not summary.get("exists"):
            value = None
        else:
            model = summary.get("campaign")
            if (summary.get("health") != "ready" or type(model) is not dict
                    or model.get("slug") != campaign or model.get("system") != "DND-5E"):
                return unavailable("Prepared campaign availability is invalid.", initial=True)
            if optional and (any(type(model.get(key)) is not str for key in ("title", "summary"))
                    or type(model.get("current_session")) is not int or model["current_session"] < 0):
                return unavailable("Prepared campaign metadata is invalid.", initial=True)
            if write and request.endpoint in _CAMPAIGN_CONTEXT_ENDPOINTS:
                if (any(type(model.get(key)) is not str for key in ("title", "summary"))
                        or type(model.get("current_session")) is not int
                        or model["current_session"] < 0):
                    unavailable("Prepared campaign metadata is invalid.")
                value = PreparedMutationCampaign(campaign, model["system"],
                    model["title"], model["summary"], model["current_session"])
            else:
                value = CampaignAccessFacts(campaign, model["system"])
        consumed = getattr(g, "prepared_campaign_reads", None)
        if consumed is None:
            consumed = g.prepared_campaign_reads = []
        consumed.append((campaign, token, write))
        cache[campaign] = (token, value)
        return True, value
    finally:
        if owned:
            db.rollback()


def close_prepared_write_context(campaign, character):
    """Close scoped prerequisites/auth inside the existing writer reservation.

    Called before prepared CAS and before the wrapper commits native fallback.
    No check here occurs after commit and no mutation is replayed.
    """
    if not has_request_context():
        return
    context = getattr(g, "prepared_campaign_write_context", None)
    if context is None:
        return
    from .db import get_db
    from .character_store import CharacterStateConflictError, source_writer_reserved
    from .prepared_campaign_availability import campaign_token

    db = get_db()
    if (type(context) is not tuple or len(context) != 4
            or context[:2] != (campaign, character)
            or not participating_write_request(campaign, character)
            or not source_writer_reserved(db)
            or campaign_token(db, campaign) != context[3]
            or any(scope != campaign or campaign_token(db, scope, include_directory=directory) != token
                   for scope, token, directory in getattr(g, "prepared_campaign_reads", ()))
            or _access_observation(db, campaign) != context[2]):
        raise CharacterStateConflictError("Campaign inputs or access changed before saving.")
    g.prepared_campaign_write_closed = True


def _access_observation(db, campaign):
    """Current auth/state rows only, never a character/content permission cache."""
    actors = {actor.id: actor for actor in
              (getattr(g, "current_user", None), getattr(g, "authenticated_user", None))
              if actor is not None}
    ids = tuple(sorted(actors))
    if ids:
        marks = ",".join("?" for _ in ids)
        users = tuple(tuple(row) for row in db.execute(
            "SELECT id,status,is_admin,auth_version FROM main.users WHERE id IN (" + marks + ") ORDER BY id", ids).fetchall())
        expected = tuple((uid, actors[uid].status, int(actors[uid].is_admin), actors[uid].auth_version) for uid in ids)
        if users != expected or any(row[1] != "active" for row in users):
            return None
    else:
        users = ()
    current = getattr(g, "current_user", None)
    uid = current.id if current is not None else 0
    memberships = tuple(tuple(row) for row in db.execute("""SELECT id,user_id,campaign_slug,role,status
        FROM main.campaign_memberships WHERE user_id=? AND campaign_slug=? AND status='active' ORDER BY id""", (uid,campaign)).fetchall())
    expected_memberships = tuple(sorted((row.id,row.user_id,row.campaign_slug,row.role,row.status)
        for row in getattr(g,"current_memberships",[]) if row.campaign_slug==campaign and row.status=='active'))
    if memberships != expected_memberships:
        return None
    assignments = tuple(tuple(row) for row in db.execute("""SELECT id,user_id,character_slug
        FROM main.character_assignments WHERE campaign_slug=? AND user_id=? ORDER BY id""",(campaign,uid)).fetchall())
    visibility = tuple(tuple(row) for row in db.execute("""SELECT scope,visibility FROM main.campaign_visibility_settings
        WHERE campaign_slug=? ORDER BY scope""",(campaign,)).fetchall())
    sessions = []
    for attribute, table in (("current_session_record","sessions"),("current_api_token_record","api_tokens")):
        credential = getattr(g,attribute,None)
        if credential is None:
            continue
        from .auth_store import hash_token
        from .auth import AUTH_SESSION_KEY
        raw = (session.get(AUTH_SESSION_KEY) if table == "sessions" else
            request.headers.get("Authorization", "")[7:].strip()
            if request.headers.get("Authorization", "").lower().startswith("bearer ") else None)
        row = db.execute("SELECT id,user_id,expires_at,revoked_at,token_hash FROM main."+table+" WHERE id=?",(credential.id,)).fetchone()
        if (row is None or row[3] is not None or row[1] != credential.user_id
                or not isinstance(raw, str) or row[4] != hash_token(raw)):
            return None
        if row[2] is not None:
            try:
                if datetime.fromisoformat(row[2]) <= datetime.now(timezone.utc):
                    return None
            except (TypeError, ValueError):
                return None
        sessions.append((table,*tuple(row)))
    active = tuple(tuple(row) for row in db.execute("""SELECT id,status,started_at,ended_at
        FROM main.campaign_sessions WHERE campaign_slug=? AND status='active' ORDER BY id""",(campaign,)).fetchall())
    return users,memberships,assignments,visibility,tuple(sessions),active


def install(app):
    """Register opt-in hooks; schema changes belong to manage.py init-db."""
    if not app.config.get("PREPARED_CHARACTER_READS"):
        return

    @app.before_request
    def prepare_read_context():
        from .character_request_context import _stock_provider
        from .db import get_db
        write_route = (request.method == "POST" and request.endpoint in _WRITE_ENDPOINTS
                       and app.config.get("PREPARED_CHARACTER_WRITES") is True
                       and (request.endpoint != "character_session_rest"
                            or (request.view_args or {}).get("rest_type") == "long"))
        preview_route = (request.endpoint == "api.character_rest_preview"
                         and request.method in {"GET", "HEAD"}
                         and (request.view_args or {}).get("rest_type") == "long")
        if (request.endpoint != "character_read_view" and not is_play_character_request()
                and not write_route and not preview_route):
            return None
        g.prepared_native_admitted = _stock_provider(app.extensions.get("systems_service"),
            page_store=app.extensions.get("campaign_page_store"))
        if g.prepared_native_admitted:
            from .committed_publication import active, CommittedSourceConflict
            try:
                g.prepared_native_admitted = active()
            except CommittedSourceConflict:
                return _unavailable()
        campaign = (request.view_args or {}).get("campaign_slug")
        if g.prepared_native_admitted and campaign:
            kind = get_db().execute("""SELECT v.system_code
                FROM main.committed_source_current c
                JOIN main.committed_source_generations v USING(campaign_slug,object_kind,object_ref,revision)
                WHERE c.campaign_slug=? AND c.object_kind='config' AND c.object_ref=''
                  AND v.tombstone=0""", (campaign,)).fetchone()
            if kind is not None and kind[0] != "DND-5E":
                g.prepared_native_admitted = False
        write = bool(campaign and participating_write_request(campaign))
        read = bool(campaign and participating_request(campaign))
        roster = bool(campaign and participating_native_roster_request(campaign))
        if not campaign or not (write or read or roster):
            return None
        db = get_db()
        if db.in_transaction:
            return None if roster and not (write or read) else _unavailable()
        db.execute("BEGIN")
        try:
            observation = _access_observation(db,campaign)
            from .prepared_campaign_availability import campaign_token
            token = campaign_token(db, campaign) if write else None
        finally:
            db.rollback()
        if observation is None:
            return None if roster and not (write or read) else _unavailable()
        if write:
            from .auth import clear_campaign_visibility_cache
            clear_campaign_visibility_cache(campaign)
            g.prepared_campaign_write_context = (
                campaign, (request.view_args or {}).get("character_slug"), observation, token)
        elif roster:
            # Optional native chooser reuse owns no campaign/selected facts.
            # A missing observation declines before any card is consumed.
            g.prepared_roster_access_observation = (campaign,observation)
            if read:
                # Inventory can consume a complete prepared pane or decline to
                # its native chooser. Both paths retain the same fresh access
                # observation; closing still validates every consumed fact.
                g.prepared_access_observation = (campaign,observation)
        else:
            g.prepared_access_observation = (campaign,observation)
        return None

    @app.after_request
    def close_prepared_read(response):
        if (response.status_code < 400 and app.config.get("LIVE_DIAGNOSTICS")
                and getattr(g, "prepared_character_write", False)):
            response.headers["X-Prepared-Character-Write"] = "ready"
        reads = getattr(g,"prepared_character_reads",())
        campaigns = getattr(g,"prepared_campaign_reads",())
        if request.method == "POST" and getattr(g, "prepared_campaign_write_context", None) is not None:
            # A success response acknowledges an action whose source/auth
            # closure ran before commit. A later change must not turn that
            # receipt into an apparent failed write or invite a replay.
            response.headers["Cache-Control"] = "private, no-store"
            if campaigns and app.config.get("LIVE_DIAGNOSTICS"):
                response.headers["X-Prepared-Campaign-Access"] = "prepared"
            return response
        if not reads and not campaigns:
            return response
        if response.status_code >= 400:
            response.headers["Cache-Control"] = "private, no-store"
            return response
        if not producer_identity_available():
            return _unavailable()
        from .db import get_db, get_db_query_metrics
        from .prepared_character_store import current_token, current_live_observation
        from .prepared_campaign_availability import campaign_token
        db = get_db()
        if db.in_transaction:
            return _unavailable()
        # The view's snapshot is closed. This is a genuinely new observation.
        db.execute("BEGIN")
        try:
            valid = all(current_token(db,campaign,character)==token
                and current_live_observation(db,campaign,character)==observation
                for campaign,character,token,observation in reads)
            valid = valid and all(
                campaign_token(db, campaign, include_directory=directory) == token
                for campaign, token, directory in campaigns)
            prior = (getattr(g,"prepared_roster_access_observation",None)
                     if participating_native_roster_request((request.view_args or {}).get("campaign_slug"))
                     else getattr(g,"prepared_access_observation",None))
            valid = valid and prior is not None and _access_observation(db,prior[0])==prior[1]
        finally:
            db.rollback()
        if not valid:
            return _unavailable()
        response.headers["Cache-Control"] = "private, no-store"
        response.headers["X-Prepared-Character"] = "ready" if reads else "campaign"
        if reads and getattr(g, "prepared_equipment_dependency_admitted", False):
            response.headers["X-Prepared-Equipment-Dependency"] = "source-neutral-equipped-v1"
        if reads and getattr(g, "prepared_inventory_quantity_dependency_admitted", False):
            response.headers["X-Prepared-Inventory-Dependency"] = "source-neutral-positive-quantity-v1"
        if reads:
            import hashlib, json
            response.headers["X-Prepared-Character-Baseline"] = hashlib.sha256(
                json.dumps([(campaign,character,token) for campaign,character,token,_live in reads],
                           separators=(",", ":")).encode()).hexdigest()[:20]
        if app.config.get("LIVE_DIAGNOSTICS"):
            metrics = get_db_query_metrics()
            response.headers["X-Prepared-SQL-Count"] = str(metrics.get("query_count",0))
        return response
