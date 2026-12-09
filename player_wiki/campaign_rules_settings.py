"""Campaign opt-in immutable settings. Catalogs, access and Character state stay live."""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
import hashlib
import json
import uuid
import sqlite3
import sys

from flask import g, has_app_context

from ._native_read_policy import _capture_function_recipe, _function_recipe_matches
from .source_transaction import source_callbacks_are_opaque

ABI = 'campaign-rules-settings/v1'
_bound = ContextVar('campaign_rules_settings', default=None)
SCHEMA_SQL = '''
CREATE TABLE campaign_rules_config_projections (
 campaign_slug TEXT NOT NULL, object_kind TEXT NOT NULL DEFAULT 'config' CHECK(object_kind='config'),
 object_ref TEXT NOT NULL DEFAULT '' CHECK(object_ref=''), config_revision INTEGER NOT NULL,
 config_sha256 TEXT NOT NULL, payload_json TEXT NOT NULL,
 PRIMARY KEY(campaign_slug,config_revision),
 FOREIGN KEY(campaign_slug,object_kind,object_ref,config_revision)
 REFERENCES committed_source_generations(campaign_slug,object_kind,object_ref,revision));
CREATE TABLE campaign_rules_preparations (
 id TEXT PRIMARY KEY, campaign_slug TEXT NOT NULL, config_revision INTEGER NOT NULL,
 payload_json TEXT NOT NULL, digest TEXT NOT NULL, abi TEXT NOT NULL,
 created_at TEXT NOT NULL, actor_user_id INTEGER NOT NULL,
 UNIQUE(campaign_slug,id),
 FOREIGN KEY(campaign_slug,config_revision) REFERENCES campaign_rules_config_projections(campaign_slug,config_revision));
CREATE TABLE campaign_rules_selections (
 campaign_slug TEXT PRIMARY KEY, preparation_id TEXT NOT NULL, serial INTEGER NOT NULL CHECK(serial>0),
 enabled INTEGER NOT NULL CHECK(enabled IN (0,1)),
 FOREIGN KEY(campaign_slug,preparation_id) REFERENCES campaign_rules_preparations(campaign_slug,id));
CREATE TRIGGER rules_projection_immutable_update BEFORE UPDATE ON campaign_rules_config_projections BEGIN SELECT RAISE(ABORT,'Rules projection is immutable'); END;
CREATE TRIGGER rules_projection_immutable_delete BEFORE DELETE ON campaign_rules_config_projections BEGIN SELECT RAISE(ABORT,'Rules projection is immutable'); END;
CREATE TRIGGER rules_preparation_immutable_update BEFORE UPDATE ON campaign_rules_preparations BEGIN SELECT RAISE(ABORT,'Rules preparation is immutable'); END;
CREATE TRIGGER rules_preparation_immutable_delete BEFORE DELETE ON campaign_rules_preparations BEGIN SELECT RAISE(ABORT,'Rules preparation is immutable'); END;
CREATE TRIGGER rules_selection_insert BEFORE INSERT ON campaign_rules_selections WHEN NEW.enabled=1 BEGIN
 SELECT CASE WHEN NOT EXISTS (
 SELECT 1 FROM campaign_rules_preparations p JOIN committed_source_current c ON c.campaign_slug=p.campaign_slug AND c.object_kind='config' AND c.object_ref=''
 JOIN campaign_rules_config_projections q ON q.campaign_slug=c.campaign_slug AND q.config_revision=c.revision
 WHERE p.campaign_slug=NEW.campaign_slug AND p.id=NEW.preparation_id AND p.payload_json=q.payload_json AND p.abi='campaign-rules-settings/v1')
 THEN RAISE(ABORT,'Rules preparation differs from current config') END; END;
CREATE TRIGGER rules_selection_update BEFORE UPDATE ON campaign_rules_selections BEGIN
 SELECT CASE WHEN NEW.serial!=OLD.serial+1 THEN RAISE(ABORT,'Rules selection serial conflict') END;
 SELECT CASE WHEN NEW.enabled=1 AND NOT EXISTS (
 SELECT 1 FROM campaign_rules_preparations p JOIN committed_source_current c ON c.campaign_slug=p.campaign_slug AND c.object_kind='config' AND c.object_ref=''
 JOIN campaign_rules_config_projections q ON q.campaign_slug=c.campaign_slug AND q.config_revision=c.revision
 WHERE p.campaign_slug=NEW.campaign_slug AND p.id=NEW.preparation_id AND p.payload_json=q.payload_json AND p.abi='campaign-rules-settings/v1')
 THEN RAISE(ABORT,'Rules preparation differs from current config') END; END;
CREATE TRIGGER rules_selection_no_delete BEFORE DELETE ON campaign_rules_selections BEGIN SELECT RAISE(ABORT,'Deactivate rules settings explicitly'); END;
CREATE TRIGGER rules_config_insert BEFORE INSERT ON committed_source_current WHEN NEW.object_kind='config' BEGIN
 SELECT CASE WHEN NOT EXISTS (SELECT 1 FROM campaign_rules_config_projections q JOIN committed_source_generations z
 ON z.campaign_slug=q.campaign_slug AND z.object_kind='config' AND z.object_ref='' AND z.revision=q.config_revision
 WHERE q.campaign_slug=NEW.campaign_slug AND q.config_revision=NEW.revision AND q.config_sha256=z.primary_sha256)
 THEN RAISE(ABORT,'Config requires rules projection') END;
 SELECT CASE WHEN EXISTS (SELECT 1 FROM campaign_rules_selections s JOIN campaign_rules_preparations p ON p.id=s.preparation_id
 JOIN campaign_rules_config_projections q ON q.campaign_slug=NEW.campaign_slug AND q.config_revision=NEW.revision
 WHERE s.campaign_slug=NEW.campaign_slug AND s.enabled=1 AND p.payload_json!=q.payload_json)
 THEN RAISE(ABORT,'Deactivate prepared rules settings before changing rules settings') END; END;
CREATE TRIGGER rules_config_update BEFORE UPDATE ON committed_source_current WHEN NEW.object_kind='config' BEGIN
 SELECT CASE WHEN NOT EXISTS (SELECT 1 FROM campaign_rules_config_projections q JOIN committed_source_generations z
 ON z.campaign_slug=q.campaign_slug AND z.object_kind='config' AND z.object_ref='' AND z.revision=q.config_revision
 WHERE q.campaign_slug=NEW.campaign_slug AND q.config_revision=NEW.revision AND q.config_sha256=z.primary_sha256)
 THEN RAISE(ABORT,'Config requires rules projection') END;
 SELECT CASE WHEN EXISTS (SELECT 1 FROM campaign_rules_selections s JOIN campaign_rules_preparations p ON p.id=s.preparation_id
 JOIN campaign_rules_config_projections q ON q.campaign_slug=NEW.campaign_slug AND q.config_revision=NEW.revision
 WHERE s.campaign_slug=NEW.campaign_slug AND s.enabled=1 AND p.payload_json!=q.payload_json)
 THEN RAISE(ABORT,'Deactivate prepared rules settings before changing rules settings') END; END;
CREATE TRIGGER rules_config_delete BEFORE DELETE ON committed_source_current WHEN OLD.object_kind='config' AND EXISTS
 (SELECT 1 FROM campaign_rules_selections WHERE campaign_slug=OLD.campaign_slug AND enabled=1)
 BEGIN SELECT RAISE(ABORT,'Deactivate prepared rules settings before deleting config'); END;
'''


def project(settings):
    from .system_policy import normalize_system_code, default_systems_library_slug
    rows = settings.get('systems_sources') or []
    if type(rows) is not list:
        raise ValueError('Unsupported campaign source defaults')
    # Publication preserves native-supported JSON values, order and missing fields.
    value = {'system': normalize_system_code(settings.get('system', '')),
             'systems_library': default_systems_library_slug(settings.get('systems_library', '')),
             'systems_sources': rows,
             'allow_artificer_infusion_deactivation': settings.get('allow_artificer_infusion_deactivation') is True}
    text = json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False)
    if len(text.encode()) > 65536:
        raise ValueError('Rules settings exceed preparation limit')
    return text


def _effective_settings(payload: str) -> dict[str, object]:
    from .system_policy import resolve_systems_library_slug

    data = json.loads(payload)
    if (
        not isinstance(data, dict) or not isinstance(data.get('system'), str)
        or not isinstance(data.get('systems_library'), str)
        or not isinstance(data.get('systems_sources'), list)
    ):
        raise ValueError('Invalid rules settings projection')
    # Keep the v1 payload and its digest intact for existing immutable attestations.
    data['systems_library'] = resolve_systems_library_slug(data['system'], data['systems_library'])
    return data


def stamp(connection, campaign, revision, primary):
    from .committed_source_store import _decode_mapping
    # Publishing remains native for unusual legacy values: a nonpreparable stamp
    # still guards the projection, but cannot become an active preparation.
    try:
        payload = project(_decode_mapping(primary))
    except (TypeError, ValueError, RecursionError):
        payload = json.dumps({'unsupported_projection': hashlib.sha256(primary).hexdigest()}, sort_keys=True)
    connection.execute('INSERT INTO main.campaign_rules_config_projections VALUES (?,?,?,?,?,?)',
        (campaign, 'config', '', revision, hashlib.sha256(primary).hexdigest(), payload))


def _audit(connection, actor, campaign, event, *, metadata=None):
    from .auth_store import isoformat, utcnow
    connection.execute('INSERT INTO main.auth_audit_log(event_type,actor_user_id,campaign_slug,metadata_json,created_at) VALUES (?,?,?,?,?)',
                       (event, actor, campaign, json.dumps(metadata or {}, sort_keys=True), isoformat(utcnow())))


def authorize_actor(actor, campaign):
    from .auth_store import AuthStore
    from .committed_publication import config
    user = AuthStore().get_user_by_id(actor)
    if user is None or not user.is_active or not user.is_admin:
        raise ValueError('Current app admin authorization is required')
    config(campaign)


def _preparable_settings(settings):
    try:
        payload = project(settings)
    except (TypeError, RecursionError) as exc:
        raise ValueError('Unsupported source defaults; native settings remain available') from exc
    parsed = _effective_settings(payload)
    if parsed['system'] != 'DND-5E':
        raise ValueError('Prepared rules settings v1 supports DND-5E only')
    for row in parsed['systems_sources']:
        if type(row) is not dict or type(row.get('source_id')) is not str or ('enabled' in row and type(row['enabled']) is not bool) or ('default_visibility' in row and type(row['default_visibility']) is not str):
            raise ValueError('Unsupported source defaults; native settings remain available')
    return payload, parsed


def _preparation_choices(connection, campaign, payload, digest, selected_id):
    """Keep the existing selection and expose at most one compatible choice."""
    selected = None
    if selected_id is not None:
        selected = connection.execute(
            "SELECT id, created_at, payload_json, digest, abi, (abi=? AND digest=? AND payload_json=?) AS compatible "
            "FROM main.campaign_rules_preparations WHERE campaign_slug=? AND id=?",
            (ABI, digest, payload, campaign, selected_id),
        ).fetchone()
        if selected is not None and selected["compatible"]:
            return (selected,)
    compatible = None
    if payload is not None:
        # Use the campaign/ID index for a stable representative of equivalent
        # immutable rows. The digest narrows candidates before the exact check.
        compatible = connection.execute(
            "SELECT id, created_at, payload_json, digest, abi, 1 AS compatible FROM main.campaign_rules_preparations "
            "WHERE campaign_slug=? AND abi=? AND digest=? AND payload_json=? ORDER BY id LIMIT 1",
            (campaign, ABI, digest, payload),
        ).fetchone()
    return tuple(item for item in (selected, compatible) if item is not None)


def prepare(connection, campaign, actor):
    from .committed_publication import config, active
    from .auth_store import isoformat, utcnow
    if connection.in_transaction:
        raise ValueError('Rules preparation requires its own transaction')
    if not active(connection):
        raise ValueError('Committed campaign settings are required')
    authorize_actor(actor,campaign)
    source, settings = config(campaign, connection=connection)
    payload, parsed = _preparable_settings(settings)
    # Complete existing native catalog maintenance before owning preparation.
    from flask import current_app
    systems = current_app.extensions['systems_service']
    library = parsed['systems_library']
    if not library or systems.get_campaign_library_slug(campaign) != library:
        raise ValueError('The campaign library is unavailable for its ruleset')
    systems.ensure_builtin_library_seeded(library)
    digest = hashlib.sha256(payload.encode()).hexdigest()
    connection.execute('BEGIN IMMEDIATE')
    try:
        authorize_actor(actor,campaign)
        locked, _ = config(campaign, connection=connection)
        if locked['revision'] != source['revision']:
            raise ValueError('Campaign settings changed before preparation')
        if not catalog_ready(connection, parsed['systems_library'], parsed['system']):
            raise ValueError('The campaign Systems library is unavailable for prepared settings')
        projection_query = (
            'SELECT config_sha256, payload_json FROM main.campaign_rules_config_projections '
            'WHERE campaign_slug=? AND config_revision=?'
        )
        projection_key = (campaign, locked['revision'])
        projection = connection.execute(projection_query, projection_key).fetchone()
        if projection is None:
            stamp(connection, campaign, locked['revision'], locked['primary_bytes'])
            projection = connection.execute(projection_query, projection_key).fetchone()
        if (projection is None or projection['config_sha256'] != locked['primary_sha256']
                or projection['payload_json'] != payload):
            raise ValueError('The current campaign rules projection does not match its settings')
        selection = connection.execute(
            'SELECT preparation_id FROM main.campaign_rules_selections WHERE campaign_slug=?', (campaign,),
        ).fetchone()
        selected_id = selection['preparation_id'] if selection is not None else None
        choices = _preparation_choices(connection, campaign, payload, digest, selected_id)
        matching = next((choice for choice in choices if choice['compatible']), None)
        if matching is None:
            identifier = uuid.uuid4().hex
            connection.execute('INSERT INTO main.campaign_rules_preparations VALUES (?,?,?,?,?,?,?,?)',
                (identifier,campaign,source['revision'],payload,digest,ABI,isoformat(utcnow()),actor))
        else:
            identifier = matching['id']
        _audit(connection, actor, campaign, 'campaign_rules_prepared', metadata={
            'preparation_id': identifier, 'config_revision': locked['revision'], 'reused': matching is not None,
        })
        connection.commit()
    except BaseException:
        connection.rollback(); raise
    return identifier


def select(connection, campaign, identifier, expected_serial, actor, *, enabled=True):
    if connection.in_transaction:
        raise ValueError('Rules selection requires its own transaction')
    connection.execute('BEGIN IMMEDIATE')
    try:
        authorize_actor(actor,campaign)
        row=connection.execute('SELECT serial FROM main.campaign_rules_selections WHERE campaign_slug=?',(campaign,)).fetchone()
        actual=row['serial'] if row is not None else 0
        if type(expected_serial) is not int or expected_serial!=actual:
            raise ValueError('Rules selection changed; refresh before continuing')
        if enabled:
            from .committed_publication import active

            if not active(connection):
                raise ValueError('Committed campaign settings are required')
            preparation = connection.execute(
                'SELECT payload_json, digest, abi FROM main.campaign_rules_preparations '
                'WHERE campaign_slug=? AND id=?', (campaign, identifier),
            ).fetchone()
            if (
                preparation is None or preparation['abi'] != ABI
                or hashlib.sha256(preparation['payload_json'].encode()).hexdigest() != preparation['digest']
            ):
                raise ValueError('The selected rules preparation is unavailable or incompatible')
            settings = _effective_settings(preparation['payload_json'])
            if not catalog_ready(connection, settings['systems_library'], settings['system']):
                raise ValueError('The campaign Systems library is unavailable for prepared settings')
        if row is None:
            connection.execute('INSERT INTO main.campaign_rules_selections VALUES (?,?,1,?)',(campaign,identifier,int(enabled)))
        else:
            connection.execute('UPDATE main.campaign_rules_selections SET preparation_id=?,serial=serial+1,enabled=? WHERE campaign_slug=? AND serial=?',(identifier,int(enabled),campaign,actual))
        _audit(connection,actor,campaign,'campaign_rules_activated' if enabled else 'campaign_rules_deactivated')
        connection.commit()
    except BaseException:
        connection.rollback();raise


@dataclass(frozen=True)
class RulesInput:
    campaign: str
    serial: int
    preparation: str
    payload: str
    source_revision: int
    source_sha: str


def _metric(name):
    if has_app_context():
        counts=g.setdefault('rules_settings_metrics',{})
        counts[name]=counts.get(name,0)+1


def writer_started(connection, campaign=None):
    g._rules_write_receipts={}
    g._rules_writer_campaign=campaign
    if campaign is None:
        return
    row=connection.execute('SELECT p.payload_json FROM main.campaign_rules_selections s JOIN main.campaign_rules_preparations p ON p.id=s.preparation_id AND p.campaign_slug=s.campaign_slug WHERE s.campaign_slug=? AND s.enabled=1',(campaign,)).fetchone()
    if row is None or source_callbacks_are_opaque(connection):
        return
    from .source_transaction import install_rules_writer_guard, remove_rules_writer_guard
    if not install_rules_writer_guard(connection):
        return
    settings = _effective_settings(row['payload_json'])
    if not catalog_ready(connection, settings['systems_library'], settings['system']):
        remove_rules_writer_guard(connection)
        _metric('healing_native')


def writer_ended(connection):
    from .source_transaction import remove_rules_writer_guard
    try:
        remove_rules_writer_guard(connection)
    finally:
        g._rules_write_receipts={}
        g._rules_writer_campaign=None


def resolve(campaign):
    from .db import get_db
    from .committed_publication import CommittedSourceConflict
    connection=get_db()
    from .character_store import source_writer_reserved, source_writer_owned, CharacterStateConflictError
    writer=source_writer_reserved(connection)
    if source_writer_owned(connection) and not writer:
        _metric('unfenced_native');return None
    from .source_transaction import current_source_guard
    guard=current_source_guard(connection)
    if writer and (guard is None or g.get('_rules_writer_campaign')!=campaign):
        _metric('unfenced_native');return None
    if guard is not None and guard.failed:
        raise CharacterStateConflictError('Prepared settings require the original writer')
    row=connection.execute('''SELECT s.serial,s.preparation_id,p.abi,p.payload_json,p.digest,
        z.revision,z.primary_sha256,z.primary_bytes,z.tombstone,a.status,a.revision AS admitted_revision,
        q.payload_json AS current_payload
        FROM main.campaign_rules_selections s JOIN main.campaign_rules_preparations p ON p.id=s.preparation_id AND p.campaign_slug=s.campaign_slug
        JOIN main.committed_source_current c ON c.campaign_slug=s.campaign_slug AND c.object_kind='config' AND c.object_ref=''
        JOIN main.committed_source_generations z USING(campaign_slug,object_kind,object_ref,revision)
        JOIN main.committed_source_admission a USING(campaign_slug,object_kind,object_ref)
        LEFT JOIN main.campaign_rules_config_projections q ON q.campaign_slug=c.campaign_slug AND q.config_revision=c.revision
        WHERE s.campaign_slug=? AND s.enabled=1''',(campaign,)).fetchone()
    if row is None:
        selected = connection.execute('SELECT enabled FROM main.campaign_rules_selections WHERE campaign_slug=?',(campaign,)).fetchone()
        if selected is not None and selected['enabled']:
            raise CommittedSourceConflict('Selected campaign rules preparation is missing')
        _metric('native');return None
    if (row['abi']!=ABI or row['tombstone'] or row['status']!='admitted' or row['admitted_revision']!=row['revision']
        or hashlib.sha256(row['payload_json'].encode()).hexdigest()!=row['digest']
        or hashlib.sha256(row['primary_bytes']).hexdigest()!=row['primary_sha256'] or row['current_payload']!=row['payload_json']):
        raise CommittedSourceConflict('Prepared campaign rules settings are unavailable or incompatible')
    from .committed_publication import active
    if not active(connection):
        raise CommittedSourceConflict('Prepared settings require admitted committed authority')
    result=RulesInput(campaign,row['serial'],row['preparation_id'],row['payload_json'],row['revision'],row['primary_sha256'])
    settings = _effective_settings(result.payload)
    if not catalog_ready(connection, settings['systems_library'], settings['system']):
        _metric('healing_native');return None
    from .character_store import source_writer_reserved
    if source_writer_reserved(connection):
        if source_callbacks_are_opaque(connection):
            _metric('opaque_connection_native');return None
        old=g.setdefault('_rules_write_receipts',{}).get(campaign)
        receipt=(connection,guard,result.serial,result.preparation)
        if old is not None and old!=receipt:
            raise CommittedSourceConflict('Rules selection or writer changed during calculation')
        g._rules_write_receipts[campaign]=receipt
    if writer and (not source_writer_reserved(connection) or guard is None or guard.failed):
        raise CharacterStateConflictError('Prepared settings lost the original writer before admission')
    _metric('prepared')
    return result


@contextmanager
def bind(campaign):
    from flask import has_request_context, request
    from .db import get_db
    from .character_store import source_writer_reserved
    # Only positively fenced writes or ordinary HTTP reads consume preparation.
    # Publication/reconciliation writers with their own reservation retain native.
    if has_app_context() and (source_writer_reserved(get_db()) or (has_request_context() and request.method in {'GET','HEAD'})):
        value=resolve(campaign)
    else:
        _metric('unfenced_native')
        value=None
    token=_bound.set(value)
    try:
        yield value
    finally:
        _bound.reset(token)


def policy(campaign):
    value=_bound.get()
    if value is None or value.campaign!=campaign:
        return None
    data = _effective_settings(value.payload)
    if data['systems_library'] is None:
        return None
    _metric('policy_admissions')
    return (data['system'],data['systems_library'],data['systems_sources'],
            {'revision':value.source_revision,'primary_sha256':value.source_sha})


def ordinary_rules_binding():
    try:
        callback = _RULES_BIND_CELL.cell_contents
    except ValueError:
        return False
    return (
        sys.modules.get(__name__) is _RULES_MODULE
        and bind is _RULES_BIND
        and bind.__code__ is _RULES_BIND_CODE
        and bind.__closure__ is _RULES_BIND_CLOSURE
        and vars(bind).get("__wrapped__") is callback
        and _function_recipe_matches(_RULES_BIND_RECIPE, callback)
        and all(_function_recipe_matches(recipe, globals().get(name))
                for name, recipe in _RULES_READ_RECIPES)
    )


def ordinary_prepared_rules_basis(connection, campaign):
    from .character_combat_facts import has_native_rules_basis

    return ordinary_rules_binding() and has_native_rules_basis(connection, campaign)


def before_dml(connection,campaign):
    if not has_app_context():return
    receipt=g.get('_rules_write_receipts',{}).get(campaign)
    if receipt is None:return
    from .character_store import CharacterStateConflictError, source_writer_reserved
    from .db import get_db
    from .source_transaction import current_source_guard
    if (receipt[0] is not connection or get_db() is not connection or receipt[1] is not current_source_guard(connection)
        or receipt[1].failed or not source_writer_reserved(connection) or source_callbacks_are_opaque(connection)):
        raise CharacterStateConflictError('Prepared rules calculation lost its original writer; refresh')
    row=connection.execute('SELECT serial,preparation_id,enabled FROM main.campaign_rules_selections WHERE campaign_slug=?',(campaign,)).fetchone()
    if row is None or not row['enabled'] or (row['serial'],row['preparation_id'])!=receipt[2:]:
        raise CharacterStateConflictError('Campaign rules selection changed; refresh')


def before_commit(connection):
    if has_app_context():
        for campaign in g.get('_rules_write_receipts',{}):before_dml(connection,campaign)


@dataclass(frozen=True)
class RulesSettingsChoice:
    id: str
    created_at: str
    created_at_label: str
    compatible: bool
    settings: dict[str, object] | None


@dataclass(frozen=True)
class RulesSettingsOverview:
    supported: bool
    can_prepare: bool
    label: str
    detail: str = ""
    selected: sqlite3.Row | None = None
    choices: tuple[RulesSettingsChoice, ...] = ()
    current_settings: dict[str, object] | None = None
    using_saved: bool = False


def _display_settings(settings):
    from .campaign_visibility import VISIBILITY_LABELS, normalize_visibility_choice

    # The Systems default map uses the last configured row for each source.
    defaults = {}
    for item in settings.get('systems_sources', []):
        if isinstance(item, dict) and (source_id := str(item.get('source_id') or '').strip()):
            visibility = normalize_visibility_choice(str(item.get('default_visibility') or ''))
            defaults[source_id] = {
                'enabled': bool(item['enabled']) if 'enabled' in item else None,
                'visibility': VISIBILITY_LABELS.get(visibility, 'Library default'),
            }
    return {
        'system': settings['system'],
        'library': settings['systems_library'],
        'sources': defaults,
        'allow_infusion_deactivation': settings.get('allow_artificer_infusion_deactivation') is True,
    }


def _display_choice(row):
    from .auth_store import parse_timestamp
    from .session_presenter import format_session_timestamp

    try:
        timestamp = parse_timestamp(row['created_at'])
    except ValueError:
        timestamp = None
    settings = None
    payload = row['payload_json']
    if row['abi'] == ABI and hashlib.sha256(payload.encode()).hexdigest() == row['digest']:
        try:
            settings = _display_settings(_effective_settings(payload))
        except (ValueError, RecursionError):
            pass
    label = format_session_timestamp(timestamp) if timestamp else 'Save time unavailable'
    return RulesSettingsChoice(
        row['id'], row['created_at'], label,
        bool(row['compatible']), settings,
    )


def manager_rules_settings_overview(campaign_slug, *, include_choices=False):
    from flask import current_app
    from .committed_publication import CommittedSourceConflict, active, config, read_snapshot
    from .db import get_db
    from .system_policy import normalize_system_code, resolve_systems_library_slug

    @read_snapshot
    def inspect():
        connection = get_db()
        try:
            if not active(connection):
                return RulesSettingsOverview(False, False, "Settings unavailable",
                                             "Committed campaign settings are required.")
            source, settings = config(campaign_slug, connection=connection)
        except CommittedSourceConflict:
            return RulesSettingsOverview(False, False, "Settings unavailable",
                                         "The current campaign settings could not be verified.")
        system = normalize_system_code(settings.get("system", ""))
        if system != "DND-5E":
            return RulesSettingsOverview(False, False, "DND-5E only",
                                         "Preparation is available for DND-5E campaigns.")
        selected = connection.execute(
            "SELECT * FROM main.campaign_rules_selections WHERE campaign_slug=?", (campaign_slug,),
        ).fetchone()
        choices = ()
        current_settings = None
        if include_choices:
            current_settings = _display_settings({
                **settings,
                "system": system,
                "systems_library": resolve_systems_library_slug(system, settings.get("systems_library")),
            })
            projection = connection.execute(
                "SELECT payload_json FROM main.campaign_rules_config_projections "
                "WHERE campaign_slug=? AND config_revision=?", (campaign_slug, source["revision"]),
            ).fetchone()
            payload = projection["payload_json"] if projection is not None else None
            digest = hashlib.sha256(payload.encode()).hexdigest() if payload is not None else None
            selected_id = selected["preparation_id"] if selected is not None else None
            choices = tuple(_display_choice(row) for row in
                            _preparation_choices(connection, campaign_slug, payload, digest, selected_id))
        selected_enabled = selected is not None and selected["enabled"]
        using_saved = False
        can_prepare = False
        label, detail = "Current campaign settings", ""
        try:
            _, parsed = _preparable_settings(settings)
        except ValueError:
            label, detail = "Preparation unavailable", "The current campaign settings cannot be prepared."
        else:
            library = parsed["systems_library"]
            systems = current_app.extensions["systems_service"]
            can_prepare = bool(library and systems.get_campaign_library_slug(campaign_slug) == library
                               and catalog_ready(connection, library, parsed["system"]))
            if not can_prepare:
                label = "Catalog unavailable"
                detail = "The campaign Systems catalog must be ready before settings can be prepared."
        if selected_enabled:
            try:
                effective = resolve(campaign_slug)
            except (CommittedSourceConflict, ValueError):
                label = "Selection unavailable"
                detail = "The saved selection could not be verified. An app admin can return to current settings."
            else:
                if effective is not None:
                    using_saved = True
                    label, detail = "Saved rules settings active", ""
                elif label == "Catalog unavailable":
                    detail = "Current campaign settings are in use while the catalog is unavailable."
        return RulesSettingsOverview(True, can_prepare, label, detail, selected, choices, current_settings, using_saved)

    return inspect()


def register_routes(app):
    from flask import abort, current_app, flash, redirect, render_template, request, url_for
    from .auth import (campaign_scope_access_required, can_manage_campaign_content,
                       get_authenticated_user, get_view_as_user)
    from .db import get_db
    from .repository_store import manager_campaign_read

    @app.route('/campaigns/<campaign_slug>/manager-tools/rules-settings', methods=['GET', 'POST'])
    @campaign_scope_access_required('campaign')
    @manager_campaign_read
    def campaign_rules_settings(campaign_slug):
        if not can_manage_campaign_content(campaign_slug):
            abort(403)
        actor = get_authenticated_user()
        can_operate = bool(actor and actor.is_admin and actor.is_active and not get_view_as_user())
        if request.method == 'POST':
            if not can_operate:
                abort(403)
            connection = get_db()
            action = request.form.get('action')
            try:
                if action == 'prepare':
                    prepare(connection, campaign_slug, actor.id)
                    flash("Saved the current rules settings.", "success")
                elif action in ('activate', 'deactivate'):
                    select(connection, campaign_slug, request.form.get('preparation_id', ''),
                           int(request.form.get('expected_serial', '')), actor.id,
                           enabled=action == 'activate')
                    message = "Saved rules settings are active." if action == 'activate' else "Returned to current campaign settings."
                    flash(message, "success")
                else:
                    abort(400)
            except ValueError as exc:
                flash(str(exc), 'error')
            except (RuntimeError, sqlite3.IntegrityError):
                flash("Rules settings could not be updated. Refresh and try again.", "error")
            return redirect(url_for('campaign_rules_settings', campaign_slug=campaign_slug))
        campaign = current_app.extensions["repository_store"].get().get_campaign(campaign_slug)
        if campaign is None:
            abort(404)
        return render_template(
            "campaign_rules_settings.html", campaign=campaign, active_nav="manager_tools",
            rules=manager_rules_settings_overview(campaign_slug, include_choices=True),
            can_operate_rules=can_operate,
        )


def catalog_ready(connection, library, system="DND-5E"):
    if not library:
        return False
    from .system_policy import systems_library_matches_ruleset
    from .systems_service import BUILTIN_LIBRARY_CATALOG
    from .dnd5e_rules_reference import (DND5E_RULES_REFERENCE_SOURCE_ID,
        DND5E_RULES_REFERENCE_SENTINEL_ENTRY_KEY, DND5E_RULES_REFERENCE_VERSION,
        build_dnd5e_rules_reference_entries)
    from .systems_store import SystemsStore
    store=SystemsStore()
    row = connection.execute(
        'SELECT system_code, status FROM main.systems_libraries WHERE library_slug=?', (library,),
    ).fetchone()
    if (row is None or row[1] != 'active' or not systems_library_matches_ruleset(system, row[0])):
        return False
    expected=BUILTIN_LIBRARY_CATALOG.get(library)
    if expected is None:return True
    ids={r[0] for r in connection.execute('SELECT source_id FROM main.systems_sources WHERE library_slug=?',(library,)).fetchall()}
    if any(row['source_id'] not in ids for row in expected['sources']):return False
    sentinel = store.get_entry_seed_metadata(
        library, DND5E_RULES_REFERENCE_SENTINEL_ENTRY_KEY, connection=connection,
    )
    count = store.count_entries_for_source(library, DND5E_RULES_REFERENCE_SOURCE_ID, connection=connection)
    return (sentinel is not None and sentinel['source_id']==DND5E_RULES_REFERENCE_SOURCE_ID
        and sentinel['seed_version']==DND5E_RULES_REFERENCE_VERSION
        and count==len(build_dnd5e_rules_reference_entries()))


_RULES_MODULE = sys.modules[__name__]
_RULES_BIND = bind
_RULES_BIND_CODE = bind.__code__
_RULES_BIND_CLOSURE = bind.__closure__
(_RULES_BIND_CELL,) = _RULES_BIND_CLOSURE
_RULES_BIND_RECIPE = _capture_function_recipe(_RULES_BIND_CELL.cell_contents)
_RULES_READ_RECIPES = tuple(
    (name, _capture_function_recipe(globals()[name])) for name in ("resolve", "policy")
)
