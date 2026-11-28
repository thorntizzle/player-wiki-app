"""Campaign opt-in immutable settings. Catalogs, access and Character state stay live."""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
import hashlib
import json
import uuid
import sqlite3

from flask import g, has_app_context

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


def _audit(connection, actor, campaign, event):
    from .auth_store import isoformat, utcnow
    connection.execute('INSERT INTO main.auth_audit_log(event_type,actor_user_id,campaign_slug,metadata_json,created_at) VALUES (?,?,?,?,?)',
                       (event, actor, campaign, '{}', isoformat(utcnow())))


def authorize_actor(actor, campaign):
    from .auth_store import AuthStore
    from .committed_publication import config
    store=AuthStore(); user=store.get_user_by_id(actor)
    membership=store.get_membership(actor,campaign,statuses=('active',))
    config(campaign)
    if user is None or not user.is_active or not (user.is_admin or membership is not None and membership.role=='dm'):
        raise ValueError('Current campaign manager authorization is required')


def prepare(connection, campaign, actor):
    from .committed_publication import config, active
    from .auth_store import isoformat, utcnow
    if connection.in_transaction:
        raise ValueError('Rules preparation requires its own transaction')
    if not active(connection):
        raise ValueError('Committed campaign settings are required')
    authorize_actor(actor,campaign)
    source, settings = config(campaign, connection=connection)
    payload = project(settings)
    parsed = json.loads(payload)
    if parsed['system'] != 'DND-5E':
        raise ValueError('Prepared rules settings v1 supports DND-5E only')
    for row in parsed['systems_sources']:
        if type(row) is not dict or type(row.get('source_id')) is not str or ('enabled' in row and type(row['enabled']) is not bool) or ('default_visibility' in row and type(row['default_visibility']) is not str):
            raise ValueError('Unsupported source defaults; native settings remain available')
    # Complete existing native catalog maintenance before owning preparation.
    from flask import current_app
    current_app.extensions['systems_service'].ensure_builtin_library_seeded(parsed['systems_library'])
    identifier = uuid.uuid4().hex
    connection.execute('BEGIN IMMEDIATE')
    try:
        authorize_actor(actor,campaign)
        locked, _ = config(campaign, connection=connection)
        if locked['revision'] != source['revision']:
            raise ValueError('Campaign settings changed before preparation')
        if connection.execute('SELECT 1 FROM main.campaign_rules_config_projections WHERE campaign_slug=? AND config_revision=?',(campaign,source['revision'])).fetchone() is None:
            stamp(connection,campaign,source['revision'],source['primary_bytes'])
        connection.execute('INSERT INTO main.campaign_rules_preparations VALUES (?,?,?,?,?,?,?,?)',
            (identifier,campaign,source['revision'],payload,hashlib.sha256(payload.encode()).hexdigest(),ABI,isoformat(utcnow()),actor))
        _audit(connection,actor,campaign,'campaign_rules_prepared')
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
    if row is None or vars(connection).get('_source_read_callbacks',False):
        return
    from .db import install_rules_writer_guard, remove_rules_writer_guard
    if not install_rules_writer_guard(connection):
        return
    if not catalog_ready(connection,json.loads(row['payload_json'])['systems_library']):
        remove_rules_writer_guard(connection)
        _metric('healing_native')


def writer_ended(connection):
    from .db import remove_rules_writer_guard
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
    from .db import _rules_guard
    guard=_rules_guard(connection)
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
    if not catalog_ready(connection, json.loads(result.payload)['systems_library']):
        _metric('healing_native');return None
    from .character_store import source_writer_reserved
    if source_writer_reserved(connection):
        if vars(connection).get('_source_read_callbacks',False):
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
    data=json.loads(value.payload)
    _metric('policy_admissions')
    return (data['system'],data['systems_library'],data['systems_sources'],
            {'revision':value.source_revision,'primary_sha256':value.source_sha})


def before_dml(connection,campaign):
    if not has_app_context():return
    receipt=g.get('_rules_write_receipts',{}).get(campaign)
    if receipt is None:return
    from .character_store import CharacterStateConflictError, source_writer_reserved
    from .db import _rules_guard, get_db
    if (receipt[0] is not connection or get_db() is not connection or receipt[1] is not _rules_guard(connection)
        or receipt[1].failed or not source_writer_reserved(connection) or vars(connection).get('_source_read_callbacks',False)):
        raise CharacterStateConflictError('Prepared rules calculation lost its original writer; refresh')
    row=connection.execute('SELECT serial,preparation_id,enabled FROM main.campaign_rules_selections WHERE campaign_slug=?',(campaign,)).fetchone()
    if row is None or not row['enabled'] or (row['serial'],row['preparation_id'])!=receipt[2:]:
        raise CharacterStateConflictError('Campaign rules selection changed; refresh')


def before_commit(connection):
    if has_app_context():
        for campaign in g.get('_rules_write_receipts',{}):before_dml(connection,campaign)


def register_routes(app):
    from flask import abort, request, redirect, url_for, render_template_string, flash
    from .auth import can_manage_campaign_content
    from .auth import get_current_user
    from .db import get_db
    from .auth import campaign_scope_access_required
    @app.route('/campaigns/<campaign_slug>/manager-tools/rules-settings',methods=['GET','POST'])
    @campaign_scope_access_required('campaign')
    def campaign_rules_settings(campaign_slug):
        if not can_manage_campaign_content(campaign_slug):abort(403)
        user=get_current_user()
        if user is None:abort(403)
        c=get_db()
        if request.method=='POST':
            action=request.form.get('action')
            try:
                if action=='prepare':prepare(c,campaign_slug,user.id)
                elif action in ('activate','deactivate'):
                    select(c,campaign_slug,request.form.get('preparation_id',''),int(request.form.get('expected_serial','')),user.id,enabled=action=='activate')
                else:abort(400)
            except (ValueError,RuntimeError,sqlite3.IntegrityError) as exc:flash(str(exc),'error')
            return redirect(url_for('campaign_rules_settings',campaign_slug=campaign_slug))
        choices=c.execute('SELECT id,created_at FROM main.campaign_rules_preparations WHERE campaign_slug=? ORDER BY created_at DESC',(campaign_slug,)).fetchall()
        selected=c.execute('SELECT * FROM main.campaign_rules_selections WHERE campaign_slug=?',(campaign_slug,)).fetchone()
        return render_template_string('''<h1>Rules settings</h1><p>Catalogs, Character state and access remain live.</p>
        <p>{{ 'Active' if selected and selected.enabled else 'Native settings' }}</p>
        <form method="post">{{ csrf_input() }}<button name="action" value="prepare">Prepare current settings</button></form>
        {% for item in choices %}<form method="post">{{ csrf_input() }}<input type="hidden" name="preparation_id" value="{{ item.id }}"><input type="hidden" name="expected_serial" value="{{ selected.serial if selected else 0 }}"><span>{{ item.id }}</span><button name="action" value="activate">Activate</button>{% if selected and selected.enabled and selected.preparation_id==item.id %}<button name="action" value="deactivate">Deactivate</button>{% endif %}</form>{% endfor %}''',choices=choices,selected=selected)


def catalog_ready(connection, library):
    from .systems_service import BUILTIN_LIBRARY_CATALOG
    from .dnd5e_rules_reference import (DND5E_RULES_REFERENCE_SOURCE_ID,
        DND5E_RULES_REFERENCE_SENTINEL_ENTRY_KEY, DND5E_RULES_REFERENCE_VERSION,
        build_dnd5e_rules_reference_entries)
    from .systems_store import SystemsStore
    store=SystemsStore()
    if connection.execute('SELECT 1 FROM main.systems_libraries WHERE library_slug=?',(library,)).fetchone() is None:return False
    expected=BUILTIN_LIBRARY_CATALOG.get(library)
    if expected is None:return True
    ids={r[0] for r in connection.execute('SELECT source_id FROM main.systems_sources WHERE library_slug=?',(library,)).fetchall()}
    if any(row['source_id'] not in ids for row in expected['sources']):return False
    sentinel=store.get_entry_seed_metadata(library,DND5E_RULES_REFERENCE_SENTINEL_ENTRY_KEY)
    count=store.count_entries_for_source(library,DND5E_RULES_REFERENCE_SOURCE_ID)
    return (sentinel is not None and sentinel['source_id']==DND5E_RULES_REFERENCE_SOURCE_ID
        and sentinel['seed_version']==DND5E_RULES_REFERENCE_VERSION
        and count==len(build_dnd5e_rules_reference_entries()))


def reset_restored_selections(path):
    """Called on the private staged DB before its new publication evidence seals."""
    import sqlite3
    from contextlib import closing
    with closing(sqlite3.connect(path)) as connection:
        if connection.execute("SELECT 1 FROM sqlite_schema WHERE name='campaign_rules_selections'").fetchone() is not None:
            connection.execute('UPDATE main.campaign_rules_selections SET enabled=0,serial=serial+1 WHERE enabled=1')
            connection.commit()
