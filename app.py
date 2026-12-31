"""
Sipradi SC-MPCP Control System v3.1
Flask + SQLite | python app.py | http://localhost:7860

Phase 0 / Phase 1 corrections (see PHASE_0_AND_PHASE_1_IMPLEMENTATION_PLAN.md):
one configuration source (config.py), versioned migrations (database/),
a route policy for every endpoint (services/permission_service.py), a verified
Nepali calendar, an FY lock on every write path and a single race-free
performance write path (services/submission_service.py).
"""

from flask import Flask, jsonify, request, send_file, session, redirect, render_template_string, g, Response
import sqlite3, csv, io, os, sys, json, datetime, random, string, hashlib, hmac, secrets, uuid, re, traceback
import collections
import threading
import time

import config as _config
from database import core as dbcore, runner as migrations, backup as backups
from services import audit_service, calendar_service as cal, permission_service as perm
from services import submission_service as subs, assignment_service as asg
from services import aggregation_service as aggs, scoring_service as score
from services import workflow_service as wf, evidence_service as ev
from services.errors import ApiError, problem, from_exc

try:
    import openpyxl
    HAS_OPENPYXL = True
except ImportError:
    HAS_OPENPYXL = False

# ── CONFIGURATION (single source: config.py) ───────────────────────────────
try:
    CFG = _config.load()
except _config.ConfigError as _e:
    print(f"[STARTUP] {_e.code}: {_e.message}\n  fix: {_e.fix}", file=sys.stderr)
    raise SystemExit(1)
CFG.ensure_dirs()
DATA_DIR = CFG.DATA_DIR
MASTER_DB = CFG.MASTER_DB
dbcore.BUSY_TIMEOUT_MS = CFG.BUSY_TIMEOUT_MS
PROCESS_STARTED = datetime.datetime.now()
# The factory password documented by earlier versions. Any account still using
# it is forced to change it; it is never created again.
FACTORY_PASSWORD = 'admin123'

app = Flask(__name__)
_secret, SECRET_KEY_SOURCE = CFG.secret_key()
app.secret_key = _secret
del _secret
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE=CFG.COOKIE_SAMESITE,
    SESSION_COOKIE_SECURE=CFG.SECURE_COOKIES,
    PERMANENT_SESSION_LIFETIME=datetime.timedelta(hours=CFG.SESSION_HOURS),
    MAX_CONTENT_LENGTH=(CFG.RESTORE_MAX_MB + 5) * 1024 * 1024,
)
if CFG.TRUSTED_PROXIES > 0:
    from werkzeug.middleware.proxy_fix import ProxyFix
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=CFG.TRUSTED_PROXIES, x_proto=CFG.TRUSTED_PROXIES,
                            x_host=CFG.TRUSTED_PROXIES)

_DEPT_CODE_RE = re.compile(r'^[a-z0-9_]{1,40}$')


def get_dept_db_path(dept_code):
    code = str(dept_code or '').strip().lower()
    if not _DEPT_CODE_RE.match(code):
        raise ApiError('bad_request', f"Invalid department code '{dept_code}'")
    return os.path.join(DATA_DIR, f'{code}.db')


def get_master_conn():
    c = dbcore.connect(MASTER_DB)
    _track(c)
    return c


def _track(conn):
    try:
        g.setdefault('_conns', []).append(conn)
    except RuntimeError:
        pass  # outside a request (startup, tools)
    return conn


def log_audit(action, target_type='', target_id='', detail='', **kw):
    audit_service.log_audit(action, target_type, target_id, detail,
                            master_conn_factory=lambda: dbcore.connect(MASTER_DB), **kw)


# ── PASSWORD UTILS ─────────────────────────────────────────────────────────
def hash_password(pw):
    salt = secrets.token_hex(16)
    h = hashlib.pbkdf2_hmac('sha256', pw.encode(), salt.encode(), 260000)
    return salt + ':' + h.hex()


def verify_password(pw, stored):
    try:
        salt, h = stored.split(':', 1)
        check = hashlib.pbkdf2_hmac('sha256', pw.encode(), salt.encode(), 260000)
        return hmac.compare_digest(check.hex(), h)
    except Exception:
        return False


def password_problem(pw, username=''):
    if len(pw or '') < 10:
        return 'Password must be at least 10 characters.'
    if username and pw.strip().lower() == str(username).strip().lower():
        return 'Password must not be the same as the username.'
    if pw == FACTORY_PASSWORD:
        return 'That password is not allowed.'
    return None


# ── NEPALI CALENDAR (services/calendar_service.py) ─────────────────────────
BS_MONTHS = cal.BS_MONTHS
BS_Q = cal.QUARTER


def norm_month(m):
    return cal.norm_month(m)


def bs_q(month):
    return cal.QUARTER.get(month, 'Q1')


def ad_date_to_fy_and_month(dt):
    c = cal.ad_to_bs(dt)
    return c['fy'], c['bs_month']


def uid():
    return ''.join(random.choices(string.ascii_lowercase + string.digits, k=8))


def _upd_cache(db, fy):
    subs.update_cache(db, fy)


def current_user():
    return session.get('mpcp_user')


def is_master_admin(u=None):
    u = u or current_user() or {}
    return perm.system_role(u.get('role')) == 'master_admin'


def get_db(dept_override=None):
    """Department connection for this request. master_admin must have selected a
    department (or pass ?dept=); other users always get their own department.
    Staff connections see only their own perf rows (TEMP VIEW, OD6)."""
    user = current_user()
    if not user:
        raise ApiError('not_authenticated', 'Sign in required')
    if is_master_admin(user):
        dept = dept_override or request.args.get('dept') or user.get('active_dept')
    else:
        dept = user.get('dept_code')
    if not dept:
        raise ApiError('dept_required', 'Select a department first (POST /api/auth/switch_dept)',
                       endpoint='/api/auth/switch_dept')
    path = get_dept_db_path(dept)
    if not os.path.exists(path):
        m = dbcore.connect(MASTER_DB)
        try:
            known = m.execute('SELECT 1 FROM departments WHERE code=?', (dept,)).fetchone()
        finally:
            m.close()
        if not known:
            raise ApiError('not_found', f'Department {dept} not found')
        migrations.migrate_new_department(CFG, path)
    conn = _track(dbcore.connect(path))
    g.dept_code, g.dept_path = dept, path
    if perm.system_role(user.get('role')) == 'staff':
        eid = str(user.get('employee_id') or '')
        cond = "emp_id = '" + eid.replace("'", "''") + "'" if eid else '0'
        conn.execute(f'CREATE TEMP VIEW IF NOT EXISTS perf AS SELECT * FROM main.perf WHERE {cond}')
    return conn


def R(rows): return [dict(r) for r in rows]


def validate_required(data, *fields):
    return [f for f in fields if not data.get(f)]


_STATUS_CODES = {400: 'bad_request', 401: 'not_authenticated', 403: 'forbidden_capability',
                 404: 'not_found', 409: 'duplicate_ref', 503: 'busy'}


def json_error(msg, code=400, err_code=None):
    return problem(err_code or _STATUS_CODES.get(code, 'bad_request'), msg, code)


def require_role(*roles):
    u = current_user()
    if not u: return problem('not_authenticated', 'Sign in required')
    if roles and u.get('role') not in roles and perm.system_role(u.get('role')) not in roles:
        return problem('forbidden_capability', 'Insufficient permissions')
    return None


def require_confirm(expected):
    """Typed confirmations are enforced by the server, not only the UI."""
    got = str(((request.get_json(silent=True) or {}).get('confirm')) or request.form.get('confirm', '')).strip()
    if got != str(expected):
        raise ApiError('confirm_mismatch', f"Type '{expected}' exactly to confirm", expected=str(expected))


def take_backup(kind, note=''):
    try:
        return backups.create_backup(CFG, kind, note)['id']
    except backups.BackupError as e:
        raise ApiError('backup_failed', 'Backup failed; nothing was deleted.', **e.details)


def atomic_with_master(db):
    """Attach master.db so a destructive change and its audit row share one transaction."""
    dbcore.attach(db, MASTER_DB, 'master')
    return dbcore.immediate(db)


# ── AUTH, CSRF AND THE ROUTE POLICY ────────────────────────────────────────
CSRF_EXEMPT = {'login', 'static'}
PW_CHANGE_ALLOWED = {'change_password_page', 'change_password', 'auth_me', 'logout', 'static',
                     'errors_doc'}


def _wants_json():
    return request.path.startswith('/api/') or request.path.startswith('/docs/') or \
        request.headers.get('X-Requested-With') == 'XMLHttpRequest'


@app.before_request
def auth_guard():
    g.request_id = uuid.uuid4().hex[:12]
    ep = request.endpoint
    if ep is None:
        return  # unknown route: the 404 handler answers
    pol = perm.required_for(ep, request.method)
    if pol is None or pol == perm.METHOD_NOT_IN_POLICY:
        # every route needs a policy entry for every method it accepts (tests/test_phase1.py enforces this)
        return problem('forbidden_capability', 'Route has no access policy', 403)
    if pol == perm.PUBLIC:
        return
    u = current_user()
    if u:
        u = _refresh_session_user(u)
    if not u:
        if _wants_json():
            return problem('not_authenticated', 'Sign in required', redirect='/login')
        return redirect('/login')
    if u.get('must_change') and ep not in PW_CHANGE_ALLOWED:
        if _wants_json():
            return problem('password_change_required',
                           'Your password must be changed before you continue (security update)',
                           redirect='/change_password')
        return redirect('/change_password')
    if request.method in ('POST', 'PUT', 'PATCH', 'DELETE') and ep not in CSRF_EXEMPT:
        sent = request.headers.get('X-CSRF-Token') or request.form.get('csrf_token') or ''
        if not session.get('csrf') or not hmac.compare_digest(str(sent), str(session.get('csrf'))):
            return problem('csrf_failed', 'Security check failed: reload the page and try again')
    if pol == perm.LOGIN_ONLY:
        return
    if pol == 'photo.self_or_edit':
        if perm.has('mpcp.edit', u) or (u.get('employee_id') and
                                        (request.view_args or {}).get('eid') == u.get('employee_id')):
            return
        pol = 'mpcp.edit'
    if not perm.has(pol, u):
        who = perm.GRANTED_BY.get(pol, 'master_admin')
        return problem('forbidden_capability',
                       f'Requires {pol} ({who}); ask your {"department admin" if who != "master_admin" else "system administrator"}',
                       capability=pol, role=perm.system_role(u.get('role')), granted_by=who)
    if request.method in ('POST', 'PUT', 'PATCH', 'DELETE') and ep not in IMPORT_GUARD_EXEMPT:
        busy = _import_running_for(u)
        if busy:
            e = engine.import_running_error(busy)
            resp = problem(e.code, e.detail, e.status, **e.details)
            resp.headers['Retry-After'] = '30'
            return resp


def _refresh_session_user(u):
    """Re-read the account on every request so deactivation, role changes and
    forced password changes take effect immediately."""
    m = dbcore.connect(MASTER_DB)
    try:
        row = m.execute('SELECT * FROM users WHERE id=?', (u.get('id'),)).fetchone()
    finally:
        m.close()
    if not row or not row['active']:
        session.clear()
        return None
    fresh = dict(u)
    fresh.update(role=row['role'], dept_code=row['dept_code'], full_name=row['full_name'],
                 emp_code=row['emp_code'] or '', employee_id=row['employee_id'],
                 must_change=bool(row['must_change_password']))
    if not is_master_admin(fresh):
        fresh['active_dept'] = row['dept_code']
    if fresh != u:
        session['mpcp_user'] = fresh
    return fresh


@app.after_request
def _after(resp):
    rid = getattr(g, 'request_id', '')
    if rid:
        resp.headers['X-Request-Id'] = rid
    resp.headers.setdefault('X-Content-Type-Options', 'nosniff')
    # keep legacy owner tables and effective-dated assignments equal (1b)
    if request.method in ('POST', 'PUT', 'DELETE') and resp.status_code < 400 and getattr(g, 'dept_path', None):
        try:
            c = dbcore.connect(g.dept_path)
            try:
                if asg.reconcile(c):
                    c.commit()
            finally:
                c.close()
        except Exception as e:  # noqa: BLE001 - reported by /api/health as a mismatch
            print(f'[assignments] reconcile failed request={rid}: {e}', file=sys.stderr)
    return resp


@app.teardown_request
def _close_conns(exc):
    for c in g.pop('_conns', []):
        try:
            c.close()
        except Exception:
            pass


# ── GLOBAL ERROR HANDLERS (RFC 9457) ───────────────────────────────────────
from werkzeug.exceptions import HTTPException


@app.errorhandler(ApiError)
def _api_error(e):
    return from_exc(e)


@app.errorhandler(dbcore.Busy)
def _busy(e):
    return problem('busy', 'The system is busy. Your entry was not saved. Retry')


@app.errorhandler(Exception)
def _unhandled(e):
    if isinstance(e, HTTPException):
        if e.code == 404 and _wants_json():
            return problem('not_found', f'Route not found: {request.path}', 404)
        if e.code == 405 and _wants_json():
            return problem('bad_request', f'{request.method} is not allowed on {request.path}', 405)
        return e
    if dbcore.is_busy_error(e):
        return problem('busy', 'The system is busy. Your entry was not saved. Retry')
    rid = getattr(g, 'request_id', '')
    print(f'[ERROR] request={rid} {request.method} {request.path}\n{traceback.format_exc()}', file=sys.stderr)
    return problem('server_error', f'Something went wrong (ref: {rid})', 500)


# ── STARTUP ────────────────────────────────────────────────────────────────
STARTUP = {'restore': None, 'persistent': 'unknown', 'sentinel': None, 'migrations': None}


def _db_has_data():
    for p in backups.db_files(DATA_DIR):
        try:
            c = sqlite3.connect(p)
            try:
                if os.path.basename(p) == 'master.db':
                    n = c.execute('SELECT COUNT(*) FROM users').fetchone()[0]
                else:
                    n = c.execute('SELECT COUNT(*) FROM employees').fetchone()[0]
            finally:
                c.close()
            if n:
                return True
        except sqlite3.Error:
            continue
    return False


def _persistence_check():
    had_data = _db_has_data()
    if os.path.exists(CFG.SENTINEL):
        with open(CFG.SENTINEL) as f:
            s = json.load(f)
        STARTUP['persistent'] = True
    else:
        s = {'id': secrets.token_hex(8), 'created_at': datetime.datetime.now().isoformat(timespec='seconds')}
        with open(CFG.SENTINEL, 'w') as f:
            json.dump(s, f)
        # created now while DBs already hold data: the directory did not survive
        STARTUP['persistent'] = False if had_data else 'unknown'
    STARTUP['sentinel'] = s


def _post_migration_fixups():
    m = dbcore.connect(MASTER_DB)
    try:
        # 0.6: any account still on the factory password must change it
        for u in m.execute('SELECT id, password_hash FROM users WHERE must_change_password=0').fetchall():
            if verify_password(FACTORY_PASSWORD, u['password_hash']):
                m.execute('UPDATE users SET must_change_password=1 WHERE id=?', (u['id'],))
        m.execute("DELETE FROM login_attempts WHERE ts < ?",
                  ((datetime.datetime.now() - datetime.timedelta(days=2)).isoformat(),))
        m.commit()
        # 1.6: link users to employees by id (backfilled from the emp_code match)
        for u in m.execute("SELECT id, emp_code, dept_code FROM users WHERE employee_id IS NULL "
                           "AND emp_code IS NOT NULL AND emp_code<>'' AND dept_code IS NOT NULL").fetchall():
            try:
                path = get_dept_db_path(u['dept_code'])
            except ApiError:
                continue
            if not os.path.exists(path):
                continue
            d = dbcore.connect(path)
            try:
                hits = d.execute('SELECT id, person_id FROM employees WHERE emp_code=? AND deleted_at IS NULL',
                                 (u['emp_code'],)).fetchall()
            finally:
                d.close()
            if len(hits) == 1:
                m.execute('UPDATE users SET employee_id=? WHERE id=?', (hits[0]['id'], u['id']))
        m.commit()
    finally:
        m.close()
    today = cal.today()
    for p in backups.db_files(DATA_DIR):
        if os.path.basename(p) == 'master.db':
            continue
        d = dbcore.connect(p)
        try:
            subs.purge_idempotency(d)
            asg.reconcile(d)
            now = datetime.datetime.now().isoformat()
            d.execute('INSERT OR IGNORE INTO perf_cache(fy,label,record_count,created_at,updated_at,locked) '
                      'VALUES(?,?,?,?,?,?)', (today['fy'], f"FY {today['fy']}", 0, now, now, 0))
            d.commit()
        except sqlite3.Error as e:
            print(f'[STARTUP] fixups skipped for {os.path.basename(p)}: {e}', file=sys.stderr)
        finally:
            d.close()


def ensure_admin():
    """0.6/0.13: no factory password. Returns True when at least one active
    master_admin exists (creating one only from MPCP_ADMIN_INITIAL_PASSWORD)."""
    m = dbcore.connect(MASTER_DB)
    try:
        if m.execute("SELECT COUNT(*) FROM users WHERE role='master_admin' AND active=1").fetchone()[0]:
            return True
        if m.execute('SELECT COUNT(*) FROM users').fetchone()[0] == 0 and CFG.ADMIN_INITIAL_PASSWORD:
            m.execute('INSERT INTO users(id,username,password_hash,full_name,role,dept_code,emp_code,active,'
                      'created_at,must_change_password) VALUES(?,?,?,?,?,?,?,?,?,?)',
                      (uid(), 'admin', hash_password(CFG.ADMIN_INITIAL_PASSWORD), 'Master Admin', 'master_admin',
                       None, '', 1, datetime.datetime.now().isoformat(), 1))
            m.commit()
            print('  Created admin from MPCP_ADMIN_INITIAL_PASSWORD (must change at first login)')
            return True
        return False
    finally:
        m.close()


def bootstrap():
    """Runs before the app serves requests: staged restore, persistence check,
    migrations, then data fixups. Exits with a coded message on failure."""
    STARTUP['restore'] = backups.apply_pending_restore(CFG)
    _persistence_check()
    paths = migrations.all_db_paths(DATA_DIR)
    if not CFG.AUTO_MIGRATE:
        pend = {os.path.basename(p): [m.ID for m in migrations.pending_for(p)] for p in paths}
        pend = {k: v for k, v in pend.items() if v}
        if pend:
            print(f'[STARTUP] migrations_pending: {pend}\n  fix: python tools/migrate.py --apply', file=sys.stderr)
            raise SystemExit(1)
    try:
        STARTUP['migrations'] = migrations.migrate_all(CFG)
        # first start after upgrading a legacy install: no sentinel existed yet,
        # which says nothing about persistence
        if STARTUP['persistent'] is False and 1 in STARTUP['migrations']['applied'].get(MASTER_DB, []):
            STARTUP['persistent'] = 'unknown'
    except migrations.MigrationError as e:
        print(f'[STARTUP] {e.code}: {e.message}', file=sys.stderr)
        for k, v in e.details.items():
            print(f'  {k}: {v}', file=sys.stderr)
        if e.code == 'duplicates_found':
            print('  fix: resolve the listed rows (OD11), then run python tools/migrate.py --dry-run', file=sys.stderr)
        elif e.code == 'migrate_lock_held':
            print('  fix: stop the other process', file=sys.stderr)
        else:
            print('  fix: restore the pre-migration backup with python tools/restore.py '
                  f"{e.details.get('backup_id') or '<id>'} --yes, or fix the cause and restart", file=sys.stderr)
        raise SystemExit(1)
    _post_migration_fixups()


# When run as the server, take the app lock BEFORE touching any data (staged
# restore, migrations), so a second process can never act on a live data dir.
_APP_LOCK = None
if __name__ == '__main__':
    _APP_LOCK = dbcore.FileLock(CFG.APP_LOCK)
    try:
        _APP_LOCK.acquire(0)
    except dbcore.LockHeld:
        print(f'[STARTUP] app_running: another MPCP process holds {CFG.APP_LOCK}\n  fix: stop the other process',
              file=sys.stderr)
        raise SystemExit(1)
bootstrap()

# ── EMPLOYEES ──────────────────────────────────────────────────────────────
def enrich_emp(e, db):
    r = dict(e)
    r['role_ids']   = [x['role_id'] for x in db.execute("SELECT role_id FROM emp_roles WHERE emp_id=?", (r['id'],))]
    r['mp_ids']     = [x['mp_id']   for x in db.execute("SELECT mp_id FROM emp_mps WHERE emp_id=?",   (r['id'],))]
    r['cp_ids']     = [x['cp_id']   for x in db.execute("SELECT cp_id FROM emp_cps WHERE emp_id=?",   (r['id'],))]
    # sector_ids — try emp_sectors junction table first, fallback to emp_roles/dept
    try:
        r['sector_ids'] = [x[0] for x in db.execute("SELECT sector_id FROM emp_sectors WHERE emp_id=? ORDER BY is_primary DESC", (r['id'],)).fetchall()]
    except Exception:
        r['sector_ids'] = []
    # loc_ids — try emp_locations junction table first, fallback to loc_emps
    try:
        r['loc_ids'] = [x[0] for x in db.execute("SELECT loc_id FROM emp_locations WHERE emp_id=? ORDER BY is_primary DESC", (r['id'],)).fetchall()]
    except Exception:
        try:
            r['loc_ids'] = [x[0] for x in db.execute("SELECT loc_id FROM loc_emps WHERE emp_id=?", (r['id'],)).fetchall()]
        except Exception:
            r['loc_ids'] = []
    r.pop('photo', None)  # served via /api/employees/photos to keep list payload small
    return r

def show_deleted():
    """'Show deleted' toggle: dept_admin and above only."""
    return request.args.get('include_deleted') in ('1', 'true') and perm.has('history.restore')


def active_clause(alias=''):
    return '' if show_deleted() else f' AND {alias}deleted_at IS NULL'


def assert_unique(db, table, col, value, exclude_id=None, code='duplicate_ref'):
    """Duplicate refs / codes are rejected with 409, naming the existing row."""
    if not value:
        return
    row = db.execute(f"SELECT * FROM {table} WHERE {col}=? AND deleted_at IS NULL AND id IS NOT ?",
                     (value, exclude_id)).fetchone()
    if row:
        label = row['name'] if 'name' in row.keys() else row['title']
        kind = {'employees': 'Employee code', 'mps': 'MP ref', 'cps': 'CP ref'}[table]
        raise ApiError(code, f"{kind} {value} already exists ({label}); edit it, or Restore it if deleted",
                       value=value, existing_id=row['id'])
    # a soft-deleted row may hold the same code or ref: allowed (partial unique index)


_KINDS = {
    'employee': ('employees', 'emp_code', "SELECT COUNT(*) FROM main.perf WHERE emp_id=?",
                 [('mp_owners', 'emp_id'), ('cp_owners', 'emp_id'), ('emp_roles', 'emp_id'), ('emp_mps', 'emp_id'),
                  ('emp_cps', 'emp_id'), ('emp_locations', 'emp_id'), ('location_employees', 'emp_id'),
                  ('emp_sectors', 'emp_id')]),
    'mp': ('mps', 'ref', "SELECT COUNT(*) FROM main.perf WHERE mp_id=? OR mp_ref=(SELECT ref FROM main.mps WHERE id=?)",
           [('mp_owners', 'mp_id'), ('emp_mps', 'mp_id'), ('role_mps', 'mp_id')]),
    'cp': ('cps', 'ref', "SELECT COUNT(*) FROM main.perf WHERE cp_id=? OR cp_ref=(SELECT ref FROM main.cps WHERE id=?)",
           [('cp_owners', 'cp_id'), ('emp_cps', 'cp_id'), ('role_cps', 'cp_id')]),
}


def soft_delete(db, kind, ids, hard=False):
    """Every delete path is a soft delete (1.3). Soft-deleted items disappear from
    entry and master lists but stay resolvable in reports; owner links are kept
    so Restore is lossless. Hard delete: master_admin only, only for an item with
    no performance history, audited. Performance rows are never touched."""
    table, label_col, hist_sql, junctions = _KINDS[kind]
    u = current_user() or {}
    if hard and not perm.has('hard.delete', u):
        raise ApiError('forbidden_capability', 'Hard delete requires hard.delete (master_admin)',
                       capability='hard.delete')
    now = datetime.datetime.now().isoformat(timespec='seconds')
    done = []
    with atomic_with_master(db):
        for item in ids:
            row = db.execute(f'SELECT * FROM main.{table} WHERE id=?', (item,)).fetchone()
            if not row:
                continue
            if hard:
                n = db.execute(hist_sql, (item,) * hist_sql.count('?')).fetchone()[0]
                if n:
                    raise ApiError('has_history', f'{row[label_col]} has {n} performance rows; it can only be '
                                   'soft-deleted', rows=n)
                db.execute(f'DELETE FROM main.{table} WHERE id=?', (item,))
                for t, c in junctions:
                    db.execute(f'DELETE FROM main.{t} WHERE {c}=?', (item,))
                action = f'{kind.upper()}_HARD_DELETE'
            else:
                if row['deleted_at']:
                    continue
                db.execute(f'UPDATE main.{table} SET deleted_at=?, deleted_by=? WHERE id=?',
                           (now, u.get('username', ''), item))
                if kind == 'mp':
                    db.execute('UPDATE main.cascade_links SET active=0 WHERE subordinate_mp_id=?', (item,))
                action = f'{kind.upper()}_DELETE'
            log_audit(action, kind, item, f'{"Hard" if hard else "Soft"}-deleted {row[label_col]}', conn=db,
                      dept_code=g.get('dept_code'), old=dict(row))
            done.append(item)
    return done


def restore_item(db, kind, item):
    table, label_col, _, _ = _KINDS[kind]
    row = db.execute(f'SELECT * FROM {table} WHERE id=?', (item,)).fetchone()
    if not row:
        raise ApiError('not_found', f'{kind} {item} not found')
    if not row['deleted_at']:
        return {'ok': True, 'already_active': True}
    if kind == 'employee' and row['transferred_to']:
        raise ApiError('bad_request', f"{row['emp_code']} was transferred to {row['transferred_to']}; "
                       'it cannot be restored here')
    assert_unique(db, table, label_col, row[label_col], exclude_id=item,
                  code='duplicate_emp_code' if kind == 'employee' else 'duplicate_ref')
    with atomic_with_master(db):
        db.execute(f'UPDATE main.{table} SET deleted_at=NULL, deleted_by=NULL WHERE id=?', (item,))
        if kind == 'mp':
            db.execute('UPDATE main.cascade_links SET active=1 WHERE subordinate_mp_id=?', (item,))
        log_audit(f'{kind.upper()}_RESTORE', kind, item, f'Restored {row[label_col]}', conn=db,
                  dept_code=g.get('dept_code'), old={'deleted_at': row['deleted_at']}, new={'deleted_at': None})
    return {'ok': True}


@app.route('/api/employees/<eid>/restore', methods=['POST'])
def employee_restore(eid):
    return jsonify(restore_item(get_db(), 'employee', eid))


@app.route('/api/mps/<mid>/restore', methods=['POST'])
def mp_restore(mid):
    return jsonify(restore_item(get_db(), 'mp', mid))


@app.route('/api/cps/<cid>/restore', methods=['POST'])
def cp_restore(cid):
    return jsonify(restore_item(get_db(), 'cp', cid))


@app.route('/api/employees', methods=['GET','POST'])
def employees_api():
    db = get_db()
    if request.method == 'GET':
        return jsonify([enrich_emp(e, db) for e in db.execute(
            "SELECT * FROM employees WHERE 1=1" + active_clause() + " ORDER BY level,name")])
    d = request.json or {}
    missing = validate_required(d, 'name')
    if missing: return json_error(f"Missing: {', '.join(missing)}")
    eid = d.get('id') or uid()
    if db.execute('SELECT 1 FROM employees WHERE id=?', (eid,)).fetchone():
        raise ApiError('duplicate_key', f'Employee id {eid} already exists; use PUT to edit it')
    code = (d.get('emp_code') or '').strip() or mimp.next_emp_code(db)
    assert_unique(db, 'employees', 'emp_code', code, code='duplicate_emp_code')
    db.execute("INSERT INTO employees(id,emp_code,name,role,level,dept,manager_id,email,photo) VALUES(?,?,?,?,?,?,?,?,?)",
               (eid,code,d['name'],d.get('role',''),d.get('level',3),d.get('dept','Ops'),d.get('manager_id') or None,d.get('email',''),d.get('photo','')))
    log_audit('EMP_CREATE', 'employee', eid, f"Created {d['name']} ({code})", new=d)
    # Save sector assignments
    try:
        db.execute("DELETE FROM emp_sectors WHERE emp_id=?", (eid,))
        for i, sid in enumerate(d.get('sector_ids', [])):
            db.execute("INSERT OR IGNORE INTO emp_sectors(emp_id,sector_id,is_primary) VALUES(?,?,?)", (eid, sid, 1 if i==0 else 0))
    except Exception: pass
    # Save location assignments — keep both junction tables in sync
    try:
        db.execute("DELETE FROM emp_locations WHERE emp_id=?", (eid,))
        for i, lid2 in enumerate(d.get('loc_ids', [])):
            db.execute("INSERT OR IGNORE INTO emp_locations(emp_id,loc_id,is_primary) VALUES(?,?,?)", (eid, lid2, 1 if i==0 else 0))
        # Sync location_employees (location-side table)
        db.execute("DELETE FROM location_employees WHERE emp_id=?", (eid,))
        for lid2 in d.get('loc_ids', []):
            db.execute("INSERT OR IGNORE INTO location_employees(loc_id,emp_id) VALUES(?,?)", (lid2, eid))
    except Exception: pass
    db.commit()
    return jsonify({'id': eid, 'emp_code': code})

@app.route('/api/employees/photos', methods=['GET'])
def employees_photos():
    db = get_db()
    rows = db.execute("SELECT id, photo FROM employees WHERE photo != '' AND photo IS NOT NULL").fetchall()
    return jsonify({r['id']: r['photo'] for r in rows})

@app.route('/api/employees/<eid>/photo', methods=['POST','DELETE'])
def employee_photo(eid):
    db = get_db()
    if request.method == 'DELETE':
        db.execute("UPDATE employees SET photo='' WHERE id=?", (eid,))
        db.commit()
        return jsonify({'ok': True})
    photo = (request.json or {}).get('photo','')
    if len(photo) > 700000:
        return jsonify({'error':'Image too large'}), 400
    db.execute("UPDATE employees SET photo=? WHERE id=?", (photo, eid))
    db.commit()
    return jsonify({'ok': True})

@app.route('/api/employees/<eid>', methods=['PUT','DELETE'])
def employee_api(eid):
    db = get_db()
    if request.method == 'DELETE':
        soft_delete(db, 'employee', [eid], hard=request.args.get('hard') == '1')
        return jsonify({'ok': True, 'soft_deleted': request.args.get('hard') != '1'})
    d = request.json or {}
    # Read old record for audit diff
    _old_emp = db.execute('SELECT * FROM employees WHERE id=?',(eid,)).fetchone()
    if not _old_emp:
        raise ApiError('emp_not_found', f'Employee {eid} not found')
    _old_emp = dict(_old_emp)
    if 'name' not in d:
        return json_error('Missing: name')
    new_code = (d.get('emp_code') or _old_emp.get('emp_code') or '').strip() or None
    assert_unique(db, 'employees', 'emp_code', new_code, exclude_id=eid, code='duplicate_emp_code')
    db.execute("UPDATE employees SET emp_code=?,name=?,role=?,level=?,dept=?,manager_id=?,email=?,photo=? WHERE id=?",
               (new_code,d['name'],d.get('role',''),d.get('level',3),d.get('dept','Ops'),d.get('manager_id') or None,d.get('email',''),d.get('photo', _old_emp.get('photo') or ''),eid))
    # Update sector assignments
    db.execute("DELETE FROM emp_sectors WHERE emp_id=?", (eid,))
    for i, sid in enumerate(d.get('sector_ids', [])):
        db.execute("INSERT OR IGNORE INTO emp_sectors(emp_id,sector_id,is_primary) VALUES(?,?,?)", (eid, sid, 1 if i==0 else 0))
    # Update location assignments — keep both junction tables in sync
    db.execute("DELETE FROM emp_locations WHERE emp_id=?", (eid,))
    for i, lid2 in enumerate(d.get('loc_ids', [])):
        db.execute("INSERT OR IGNORE INTO emp_locations(emp_id,loc_id,is_primary) VALUES(?,?,?)", (eid, lid2, 1 if i==0 else 0))
    db.execute("DELETE FROM location_employees WHERE emp_id=?", (eid,))
    for lid2 in d.get('loc_ids', []):
        db.execute("INSERT OR IGNORE INTO location_employees(loc_id,emp_id) VALUES(?,?)", (lid2, eid))
    db.commit()
    # Build diff for audit
    _diffs=[]
    for _k,_lbl in [('name','Name'),('role','Role'),('level','Level'),('dept','Dept'),('emp_code','Emp Code'),('email','Email')]:
        _ov=str(_old_emp.get(_k,'')); _nv=str(d.get(_k,''))
        if _ov!=_nv: _diffs.append(_lbl+': '+_ov+' → '+_nv)
    _detail='; '.join(_diffs) if _diffs else 'No field changes'
    log_audit('EMP_UPDATE','employee',eid,_detail)
    return jsonify({'ok': True})

@app.route('/api/emp_links/<eid>', methods=['GET','POST'])
def emp_links(eid):
    db = get_db()
    if request.method == 'GET':
        return jsonify({
            'role_ids': [r['role_id'] for r in db.execute("SELECT role_id FROM emp_roles WHERE emp_id=?", (eid,))],
            'mp_ids':   [r['mp_id']   for r in db.execute("SELECT mp_id FROM emp_mps WHERE emp_id=?",   (eid,))],
            'cp_ids':   [r['cp_id']   for r in db.execute("SELECT cp_id FROM emp_cps WHERE emp_id=?",   (eid,))]})
    d = request.json or {}

    # Collect OLD ownership so we can clean up mp_owners/cp_owners on removal
    old_mp_ids = {r['mp_id'] for r in db.execute("SELECT mp_id FROM emp_mps WHERE emp_id=?", (eid,))}
    old_cp_ids = {r['cp_id'] for r in db.execute("SELECT cp_id FROM emp_cps WHERE emp_id=?", (eid,))}

    for t in ['emp_roles','emp_mps','emp_cps']:
        db.execute(f"DELETE FROM {t} WHERE emp_id=?", (eid,))

    new_mp_ids = set()
    new_cp_ids = set()

    # Save role memberships (just the role link — do NOT auto-expand to MPs/CPs)
    # The explicit mp_ids/cp_ids from the UI are the source of truth.
    # This allows users to assign a role but exclude individual MPs or CPs.
    for rid in d.get('role_ids',[]):
        db.execute("INSERT OR IGNORE INTO emp_roles(emp_id,role_id) VALUES(?,?)", (eid, rid))

    # Explicit MP/CP lists sent by the client are authoritative
    for mid in d.get('mp_ids',[]):
        db.execute("INSERT OR IGNORE INTO emp_mps(emp_id,mp_id) VALUES(?,?)", (eid, mid))
        db.execute("INSERT OR IGNORE INTO mp_owners(mp_id,emp_id) VALUES(?,?)", (mid, eid))
        new_mp_ids.add(mid)
    for cid in d.get('cp_ids',[]):
        db.execute("INSERT OR IGNORE INTO emp_cps(emp_id,cp_id) VALUES(?,?)", (eid, cid))
        db.execute("INSERT OR IGNORE INTO cp_owners(cp_id,emp_id) VALUES(?,?)", (cid, eid))
        new_cp_ids.add(cid)

    # Remove from mp_owners/cp_owners for anything no longer in the explicit list
    for mid in old_mp_ids - new_mp_ids:
        db.execute("DELETE FROM mp_owners WHERE mp_id=? AND emp_id=?", (mid, eid))
    for cid in old_cp_ids - new_cp_ids:
        db.execute("DELETE FROM cp_owners WHERE cp_id=? AND emp_id=?", (cid, eid))

    db.commit()
    return jsonify({'ok': True})


@app.route('/api/employees/template')
def employees_template():
    if not HAS_OPENPYXL: return json_error('openpyxl not installed')
    import io
    wb = openpyxl.Workbook()
    ws = wb.active; ws.title = 'Employees'
    headers = ['emp_code','name','role','level','department','manager_code','email']
    ws.append(headers)
    ws.append(['EMP000001','John Doe','Manager - Logistics',2,'CVBU','','john@example.com'])
    ws.append(['EMP000002','Jane Smith','Officer - Logistics',3,'CVBU','EMP000001','jane@example.com'])
    # Bold header row
    from openpyxl.styles import Font, PatternFill
    for cell in ws[1]:
        cell.font = Font(bold=True)
        cell.fill = PatternFill('solid', fgColor='ED1C24')
    # Column widths
    for col, w in zip('ABCDEFG', [15,25,35,8,15,15,30]):
        ws.column_dimensions[col].width = w
    buf = io.BytesIO()
    wb.save(buf); buf.seek(0)
    from flask import Response
    return Response(buf.read(),
        mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        headers={'Content-Disposition':'attachment;filename=employee_import_template.xlsx'})

# ── row cap shared by the legacy perf imports (C.10 E23) ─────────────────────
def _row_cap(n):
    from services.import_readers import limits
    cap = limits()['max_rows']
    if n > cap:
        raise ApiError('file_too_large', f'The file has {n} rows, over the limit of {cap} (MPCP_IMPORT_MAX_ROWS)',
                       status=413, limit=cap, actual=n, env_var='MPCP_IMPORT_MAX_ROWS')


def _legacy_master_import(kind):
    """The old one-request master upload routes, now thin wrappers over the import
    engine (DM-1): same URL and response shape, plus batch history and undo."""
    f = request.files.get('file')
    if not f or not f.filename: return json_error('No file')
    ext = os.path.splitext(f.filename)[1].lower()
    if ext not in ('.xlsx', '.xlsm', '.csv'):
        raise ApiError('file_type', f"Unsupported file type '{ext or '(none)'}'; upload .xlsx or .csv")
    db = get_db()
    tmp = _save_upload(f, ext)
    try:
        return jsonify(mimp.run_legacy(db, _master_conn(), CFG, current_user(), kind, tmp, f.filename, MASTER_DB))
    finally:
        _drop_upload(tmp)


@app.route('/api/employees/import', methods=['POST'])
def import_employees():
    """Upsert employees on emp_code (B.2): blank cells keep stored values, #CLEAR clears,
    unknown manager codes reject the row, the template's example rows are skipped."""
    return _legacy_master_import('employees')

# ── MPs ────────────────────────────────────────────────────────────────────
def enrich_mp(m, db):
    r = dict(m)
    r['owner_ids'] = [x['emp_id'] for x in db.execute("SELECT emp_id FROM mp_owners WHERE mp_id=?", (r['id'],))]
    # kpi_c/kpi_nc/kpi_total are counts the owner typed on the MP master. They are
    # kept and still editable, but no percentage is derived from them any more: it
    # was a fifth figure for an MP, shown as the MP's headline number while the
    # scored figure sat under it as a footnote (D10). The MP's figure now comes
    # from /api/analytics/summary like every other entity's.
    return r

def _save_owners(db, kind, item_id, owner_ids):
    db.execute(f"DELETE FROM {kind}_owners WHERE {kind}_id=?", (item_id,))
    for eid in owner_ids or []:
        db.execute(f"INSERT OR IGNORE INTO {kind}_owners({kind}_id,emp_id) VALUES(?,?)", (item_id, eid))


def _diff(old, new, fields):
    out = []
    for k, lbl in fields:
        ov, nv = str(old.get(k, '') if old else ''), str(new.get(k, ''))
        if ov != nv:
            out.append(f'{lbl}: {ov} -> {nv}')
    return '; '.join(out)


@app.route('/api/mps', methods=['GET','POST'])
def mps_api():
    db = get_db()
    if request.method == 'GET':
        return jsonify([enrich_mp(m, db) for m in db.execute("SELECT * FROM mps WHERE 1=1" + active_clause() + " ORDER BY ref")])
    d = request.json or {}
    missing = validate_required(d, 'ref', 'title')
    if missing: return json_error(f"Missing: {', '.join(missing)}")
    mid = d.get('id') or uid()
    if db.execute('SELECT 1 FROM mps WHERE id=?', (mid,)).fetchone():
        raise ApiError('duplicate_key', f'MP id {mid} already exists; use PUT to edit it')
    assert_unique(db, 'mps', 'ref', d['ref'].strip())
    db.execute("INSERT INTO mps(id,ref,title,target,freq,kpi_c,kpi_nc,kpi_total) VALUES(?,?,?,?,?,?,?,?)",
               (mid,d['ref'].strip(),d['title'],d.get('target',''),d.get('freq','Monthly'),d.get('kpi_c',0),d.get('kpi_nc',0),d.get('kpi_total',0)))
    _save_owners(db, 'mp', mid, d.get('owner_ids'))
    asg.snapshot(db, 'mp', mid, (current_user() or {}).get('username', ''), 'created')
    db.commit()
    log_audit('MP_CREATE', 'mp', mid, f"Created MP {d['ref']}", new=d)
    return jsonify({'id': mid})

@app.route('/api/mps/<mid>', methods=['PUT','DELETE'])
def mp_api(mid):
    db = get_db()
    if request.method == 'DELETE':
        soft_delete(db, 'mp', [mid], hard=request.args.get('hard') == '1')
        return jsonify({'ok': True})
    d = request.json or {}
    old = db.execute('SELECT * FROM mps WHERE id=?', (mid,)).fetchone()
    if not old:
        raise ApiError('not_found', f'MP {mid} not found')
    old = dict(old)
    missing = validate_required(d, 'ref', 'title')
    if missing: return json_error(f"Missing: {', '.join(missing)}")
    assert_unique(db, 'mps', 'ref', d['ref'].strip(), exclude_id=mid)
    db.execute("UPDATE mps SET ref=?,title=?,target=?,freq=?,kpi_c=?,kpi_nc=?,kpi_total=? WHERE id=?",
               (d['ref'].strip(),d['title'],d.get('target',''),d.get('freq','Monthly'),d.get('kpi_c',0),d.get('kpi_nc',0),d.get('kpi_total',0),mid))
    if 'owner_ids' in d:
        _save_owners(db, 'mp', mid, d.get('owner_ids'))
    asg.snapshot(db, 'mp', mid, (current_user() or {}).get('username', ''), d.get('reason', 'edited'), before=old)
    db.commit()
    log_audit('MP_UPDATE', 'mp', mid, _diff(old, d, [('ref','Ref'),('title','Title'),('target','Target'),('freq','Frequency')]) or 'MP updated',
              old=old, new=d, reason=d.get('reason', ''))
    return jsonify({'ok': True})

@app.route('/api/mps/import_excel', methods=['POST'])
def import_mps_excel():
    """Upsert MPs on ref (B.2) through the import engine; Owner_Codes replace owners as before."""
    return _legacy_master_import('mps')

@app.route('/api/mps/template_excel')
def mp_excel_template():
    wb = openpyxl.Workbook(); ws = wb.active; ws.title = "Managing Points"
    ws.append(["Ref","Title","Target","Frequency","KPI_Total","KPI_C","KPI_NC","Owner_Codes"])
    ws.append(["HODL-1","Fully compliant and timely vehicle import","1 Day","Monthly",3299,3183,116,"EMP-002,EMP-003"])
    ws.append(["HODL-2","100% NIAC Claim resolution","120 Days","Fortnightly",0,0,0,"EMP-002"])
    out = io.BytesIO(); wb.save(out); out.seek(0)
    return send_file(out, mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                     as_attachment=True, download_name='MP_Template.xlsx')

# ── CPs ────────────────────────────────────────────────────────────────────
def enrich_cp(c, db):
    r = dict(c)
    r['owner_ids'] = [x['emp_id'] for x in db.execute("SELECT emp_id FROM cp_owners WHERE cp_id=?", (r['id'],))]
    return r


_DIRECTIONS = ('higher_better', 'lower_better', 'range')
_METRIC_TYPES = ('percentage', 'count', 'duration', 'ratio')
_DEFN_FIELDS = ('metric_type', 'direction', 'target_val', 'min_val', 'max_val', 'unit',
                'tolerance_pct', 'weight')


def _cp_definition(d, old=None):
    """The scored part of a CP, validated (policy 3.1). Returns the column values.

    A CP cannot be saved without a direction and a tolerance: without them it
    produces no score at all (3.2), so accepting one would be accepting a CP that
    silently reports nothing. There is no default tolerance anywhere — OD-S1 (c)
    chose per-CP only — so this refuses rather than filling one in.

    On an edit, `old` supplies whatever the request leaves out, so a PUT that
    changes only a title keeps the CP's definition; a PUT that explicitly blanks
    the tolerance is still refused, because the saved CP must always have one.
    """
    if old is not None:
        # only what the request leaves out: a field sent as null is a request to
        # clear it, and clearing the tolerance is refused below like any other
        d = {**{k: old[k] for k in _DEFN_FIELDS},
             **{k: v for k, v in d.items() if k in _DEFN_FIELDS}}
    direction = (str(d.get('direction') or '')).strip()
    if not direction:
        raise ApiError('direction_required', 'Choose whether a higher or a lower actual is '
                       'better for this CP; the score cannot be computed without it',
                       field='direction', allowed=list(_DIRECTIONS))
    if direction not in _DIRECTIONS:
        raise ApiError('bad_request', f"direction must be one of {', '.join(_DIRECTIONS)}",
                       field='direction')
    if d.get('tolerance_pct') in (None, ''):
        raise ApiError('tolerance_required', 'Set this CP\'s tolerance. There is no default: a CP '
                       'with no tolerance produces no score (scoring policy 3.2). Enter 0 if the '
                       'target itself is the threshold.', field='tolerance_pct')
    tol = _num(d.get('tolerance_pct'))
    if tol < 0:
        raise ApiError('bad_request', 'Tolerance cannot be negative', field='tolerance_pct')
    target_val = _num(d.get('target_val'), None)
    lo, hi = _num(d.get('min_val'), None), _num(d.get('max_val'), None)
    if direction == 'range':
        if lo is None or hi is None:
            raise ApiError('bad_request', 'A range CP needs both a minimum and a maximum',
                           field='min_val')
        if lo > hi:
            raise ApiError('bad_request', f'Minimum ({lo:g}) cannot exceed maximum ({hi:g})',
                           field='min_val')
    elif target_val is None:
        raise ApiError('bad_request', 'Enter the numeric target this CP is scored against',
                       field='target_val')
    metric_type = (d.get('metric_type') or '').strip() or None
    if metric_type and metric_type not in _METRIC_TYPES:
        raise ApiError('bad_request', f"metric_type must be one of {', '.join(_METRIC_TYPES)}",
                       field='metric_type')
    weight = _num(d.get('weight'), None)
    if weight is not None and weight < 0:
        raise ApiError('bad_request', 'Weight cannot be negative', field='weight')
    return {'metric_type': metric_type, 'direction': direction, 'target_val': target_val,
            'min_val': lo, 'max_val': hi, 'unit': (d.get('unit') or '').strip() or None,
            'tolerance_pct': tol, 'weight': weight}


def _assert_mp_weights(db, mp_id, cp_id, cp_ref, weight):
    """Every CP in an MP must carry a weight, and they must total 100 (OD-S3 a).

    Checked against what the MP would hold after this save. The sum is named in
    the error and never rescaled: 3.4 rejects auto-normalising, because silently
    turning 60/60 into 50/50 changes two people's figures without telling anyone.
    """
    if not mp_id:
        return
    cps = [{'id': r['id'], 'ref': r['ref'], 'weight': r['weight']} for r in db.execute(
        'SELECT id, ref, weight FROM cps WHERE mp_id=? AND deleted_at IS NULL AND id<>?', (mp_id, cp_id))]
    cps.append({'id': cp_id, 'ref': cp_ref, 'weight': weight})
    try:
        score.check_weights(cps)
    except score.PolicyError as e:
        raise ApiError('weights_invalid', f'{e}. The CPs under this MP are '
                       + ', '.join(f"{c['ref']}: {c['weight'] if c['weight'] is not None else 'unset'}"
                                   for c in cps)
                       + '. Adjust them so they total 100 (scoring policy 3.4).',
                       field='weight', mp_id=mp_id)

@app.route('/api/cps', methods=['GET','POST'])
def cps_api():
    db = get_db()
    if request.method == 'GET':
        if request.args.get('deleted_refs') == '1':
            # refs of soft-deleted CPs, so reports can tag them "Deleted <date>"
            return jsonify(R(db.execute("SELECT ref, deleted_at FROM cps WHERE deleted_at IS NOT NULL").fetchall()))
        return jsonify([enrich_cp(c, db) for c in db.execute("SELECT * FROM cps WHERE 1=1" + active_clause() + " ORDER BY ref")])
    d = request.json or {}
    missing = validate_required(d, 'ref', 'title')
    if missing: return json_error(f"Missing: {', '.join(missing)}")
    cid = d.get('id') or uid()
    if db.execute('SELECT 1 FROM cps WHERE id=?', (cid,)).fetchone():
        raise ApiError('duplicate_key', f'CP id {cid} already exists; use PUT to edit it')
    assert_unique(db, 'cps', 'ref', d['ref'].strip())
    defn = _cp_definition(d)
    _assert_mp_weights(db, d.get('mp_id'), cid, d['ref'].strip(), defn['weight'])
    db.execute("INSERT INTO cps(id,ref,title,target,freq,source,mp_id,metric_type,direction,target_val,"
               "min_val,max_val,unit,tolerance_pct,weight) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
               (cid,d['ref'].strip(),d['title'],d.get('target',''),d.get('freq','Daily'),d.get('source',''),
                d.get('mp_id',''),defn['metric_type'],defn['direction'],defn['target_val'],defn['min_val'],
                defn['max_val'],defn['unit'],defn['tolerance_pct'],defn['weight']))
    _save_owners(db, 'cp', cid, d.get('owner_ids'))
    asg.snapshot(db, 'cp', cid, (current_user() or {}).get('username', ''), 'created')
    db.commit()
    log_audit('CP_CREATE', 'cp', cid, f"Created CP {d['ref']}", new=d)
    return jsonify({'id': cid})

@app.route('/api/cps/<cid>', methods=['PUT','DELETE'])
def cp_api(cid):
    db = get_db()
    if request.method == 'DELETE':
        # D21: deleting a CP never deletes its performance history
        soft_delete(db, 'cp', [cid], hard=request.args.get('hard') == '1')
        return jsonify({'ok': True})
    d = request.json or {}
    old = db.execute('SELECT * FROM cps WHERE id=?', (cid,)).fetchone()
    if not old:
        raise ApiError('cp_not_found', f'CP {cid} not found')
    old = dict(old)
    missing = validate_required(d, 'ref', 'title')
    if missing: return json_error(f"Missing: {', '.join(missing)}")
    assert_unique(db, 'cps', 'ref', d['ref'].strip(), exclude_id=cid)
    defn = _cp_definition(d, old=old)
    _assert_mp_weights(db, d.get('mp_id'), cid, d['ref'].strip(), defn['weight'])
    db.execute("UPDATE cps SET ref=?,title=?,target=?,freq=?,source=?,mp_id=?,metric_type=?,direction=?,"
               "target_val=?,min_val=?,max_val=?,unit=?,tolerance_pct=?,weight=? WHERE id=?",
               (d['ref'].strip(),d['title'],d.get('target',''),d.get('freq','Daily'),d.get('source',''),
                d.get('mp_id',''),defn['metric_type'],defn['direction'],defn['target_val'],defn['min_val'],
                defn['max_val'],defn['unit'],defn['tolerance_pct'],defn['weight'],cid))
    if 'owner_ids' in d:
        _save_owners(db, 'cp', cid, d.get('owner_ids'))
    asg.snapshot(db, 'cp', cid, (current_user() or {}).get('username', ''), d.get('reason', 'edited'), before=old)
    db.commit()
    log_audit('CP_UPDATE', 'cp', cid, _diff(old, dict(d, **defn), [('ref','Ref'),('title','Title'),('target','Target'),
              ('freq','Frequency'),('mp_id','MP'),('direction','Direction'),('target_val','Target value'),
              ('tolerance_pct','Tolerance %'),('weight','Weight')]) or 'CP updated',
              old=old, new=d, reason=d.get('reason', ''))
    return jsonify({'ok': True})


@app.route('/api/<kind>s/<item_id>/versions')
def item_versions(kind, item_id):
    if kind not in ('mp', 'cp'):
        raise ApiError('not_found', 'Unknown item type')
    return jsonify(asg.versions(get_db(), kind, item_id))

@app.route('/api/cps/import_excel', methods=['POST'])
def import_cps_excel():
    """Upsert CPs on ref (B.2) through the import engine: an unknown MP_Ref rejects the row
    and never detaches the CP; Owner_Codes replace owners as before."""
    return _legacy_master_import('cps')

@app.route('/api/cps/template_excel')
def cp_excel_template():
    wb = openpyxl.Workbook(); ws = wb.active; ws.title = "Checking Points"
    ws.append(["Ref","Title","Target","Frequency","Source","MP_Ref","Owner_Codes",
               "Direction","Target_Val","Unit","Tolerance_Pct","Weight","Metric_Type"])
    ws.append(["LM-VEH-1","Tracking of New Vehicles till arrival at border","100%","Monthly","Manual","HODL-1","EMP-002",
               "higher_better",100,"%",5,60,"percentage"])
    ws.append(["LM-VEH-2-B","On time custom clearance within 3 days of CC memo","3 Days","Daily","System","HODL-1","EMP-002",
               "lower_better",3,"Days",0,40,"duration"])
    out = io.BytesIO(); wb.save(out); out.seek(0)
    return send_file(out, mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                     as_attachment=True, download_name='CP_Template.xlsx')

# ── ROLES ──────────────────────────────────────────────────────────────────
@app.route('/api/roles', methods=['GET','POST'])
def roles_api():
    db = get_db()
    if request.method == 'GET':
        res = []
        for r in db.execute("SELECT * FROM roles ORDER BY code"):
            role = dict(r)
            role['mp_ids'] = [x['mp_id'] for x in db.execute("SELECT mp_id FROM role_mps WHERE role_id=?", (r['id'],))]
            role['cp_ids'] = [x['cp_id'] for x in db.execute("SELECT cp_id FROM role_cps WHERE role_id=?", (r['id'],))]
            res.append(role)
        return jsonify(res)
    d = request.json or {}
    missing = validate_required(d, 'code', 'name')
    if missing: return json_error(f"Missing: {', '.join(missing)}")
    rid = d.get('id') or uid()
    db.execute("INSERT OR REPLACE INTO roles(id,code,name,description,color) VALUES(?,?,?,?,?)",
               (rid,d['code'],d['name'],d.get('description',''),d.get('color','#1d4ed8')))
    db.execute("DELETE FROM role_mps WHERE role_id=?", (rid,))
    db.execute("DELETE FROM role_cps WHERE role_id=?", (rid,))
    for mid in d.get('mp_ids',[]): db.execute("INSERT OR IGNORE INTO role_mps(role_id,mp_id) VALUES(?,?)", (rid, mid))
    for cid in d.get('cp_ids',[]): db.execute("INSERT OR IGNORE INTO role_cps(role_id,cp_id) VALUES(?,?)", (rid, cid))
    db.commit()
    return jsonify({'id': rid})

@app.route('/api/roles/<rid>', methods=['PUT','DELETE'])
def role_api(rid):
    db = get_db()
    if request.method == 'DELETE':
        for t,c in [('roles','id'),('role_mps','role_id'),('role_cps','role_id'),('emp_roles','role_id')]:
            db.execute(f"DELETE FROM {t} WHERE {c}=?", (rid,))
        db.commit()
        return jsonify({'ok': True})
    d = request.json or {}
    db.execute("UPDATE roles SET code=?,name=?,description=?,color=? WHERE id=?",
               (d['code'],d['name'],d.get('description',''),d.get('color','#1d4ed8'),rid))
    db.execute("DELETE FROM role_mps WHERE role_id=?", (rid,))
    db.execute("DELETE FROM role_cps WHERE role_id=?", (rid,))
    for mid in d.get('mp_ids',[]): db.execute("INSERT OR IGNORE INTO role_mps(role_id,mp_id) VALUES(?,?)", (rid, mid))
    for cid in d.get('cp_ids',[]): db.execute("INSERT OR IGNORE INTO role_cps(role_id,cp_id) VALUES(?,?)", (rid, cid))
    db.commit()
    return jsonify({'ok': True})

# ── CASCADE LINKS  (NEW) ───────────────────────────────────────────────────
@app.route('/api/cascade_links', methods=['GET','POST'])
def cascade_links_api():
    db = get_db()
    if request.method == 'GET':
        rows = db.execute('''
            SELECT cl.*,
              se.name  as sup_name,  se.emp_code as sup_code,
              sub.name as sub_name, sub.emp_code as sub_code,
              cp.ref   as cp_ref,   cp.title     as cp_title,
              mp.ref   as mp_ref,   mp.title     as mp_title
            FROM cascade_links cl
            LEFT JOIN employees se   ON cl.superior_emp_id    = se.id
            LEFT JOIN employees sub  ON cl.subordinate_emp_id = sub.id
            LEFT JOIN cps       cp   ON cl.superior_cp_id     = cp.id
            LEFT JOIN mps       mp   ON cl.subordinate_mp_id  = mp.id
            ORDER BY se.name
        ''').fetchall()
        return jsonify(R(rows))

    d = request.json or {}
    missing = validate_required(d, 'superior_emp_id', 'superior_cp_id', 'subordinate_emp_id')
    if missing: return json_error(f"Missing: {', '.join(missing)}")

    # Duplicate check
    existing = db.execute(
        'SELECT id FROM cascade_links WHERE superior_cp_id=? AND subordinate_emp_id=?',
        (d['superior_cp_id'], d['subordinate_emp_id'])
    ).fetchone()
    if existing:
        return json_error('Cascade link already exists for this CP → Employee pair', 409)

    sub_mp_id    = d.get('subordinate_mp_id','').strip()
    auto_created = 0

    if not sub_mp_id:
        cp = db.execute('SELECT * FROM cps WHERE id=?', (d['superior_cp_id'],)).fetchone()
        if cp:
            new_ref   = f"AUTO-{cp['ref']}"
            new_title = f"[Auto] {(cp['title'] or cp['ref'] or 'Untitled')}"
            ex_mp = db.execute('SELECT id FROM mps WHERE ref=?', (new_ref,)).fetchone()
            if ex_mp:
                sub_mp_id = ex_mp['id']
            else:
                sub_mp_id = uid()
                db.execute('INSERT INTO mps(id,ref,title,target,freq,kpi_c,kpi_nc,kpi_total) VALUES(?,?,?,?,?,?,?,?)',
                           (sub_mp_id,new_ref,new_title,(cp['target'] or ''),(cp['freq'] or 'Monthly'),0,0,0))
                db.execute('INSERT OR IGNORE INTO mp_owners(mp_id,emp_id) VALUES(?,?)',
                           (sub_mp_id, d['subordinate_emp_id']))
            auto_created = 1

    link_id = uid()
    db.execute('INSERT INTO cascade_links(id,superior_emp_id,superior_cp_id,subordinate_emp_id,subordinate_mp_id,auto_created,created_at) VALUES(?,?,?,?,?,?,?)',
               (link_id, d['superior_emp_id'], d['superior_cp_id'],
                d['subordinate_emp_id'], sub_mp_id, auto_created,
                datetime.datetime.now().isoformat()))
    db.commit()
    return jsonify({'id': link_id, 'subordinate_mp_id': sub_mp_id, 'auto_created': bool(auto_created)})


@app.route('/api/cascade_links/<lid>', methods=['PUT','DELETE'])
def cascade_link_detail(lid):
    db = get_db()
    if request.method == 'DELETE':
        db.execute('DELETE FROM cascade_links WHERE id=?', (lid,))
        db.commit(); return jsonify({'ok': True})
    d = request.json or {}
    missing = validate_required(d, 'superior_emp_id', 'superior_cp_id', 'subordinate_emp_id')
    if missing: return json_error(f"Missing: {', '.join(missing)}")
    sub_mp_id = d.get('subordinate_mp_id','').strip()
    if not sub_mp_id:
        cp = db.execute('SELECT * FROM cps WHERE id=?', (d['superior_cp_id'],)).fetchone()
        if cp:
            new_ref = 'AUTO-'+cp['ref']
            ex_mp = db.execute('SELECT id FROM mps WHERE ref=?', (new_ref,)).fetchone()
            if ex_mp: sub_mp_id = ex_mp['id']
    db.execute(
        'UPDATE cascade_links SET superior_emp_id=?,superior_cp_id=?,subordinate_emp_id=?,subordinate_mp_id=? WHERE id=?',
        (d['superior_emp_id'],d['superior_cp_id'],d['subordinate_emp_id'],sub_mp_id,lid))
    db.commit()
    return jsonify({'ok': True})

@app.route('/api/fy_from_date')
def fy_from_date():
    date_str = request.args.get('date','')
    try:
        dt  = datetime.datetime.strptime(date_str, '%Y-%m-%d')
        fy, bs_month = ad_date_to_fy_and_month(dt)
        return jsonify({'fy': fy, 'bs_month': bs_month, 'quarter': bs_q(bs_month)})
    except Exception as e:
        return json_error(f'Invalid date: {e}')

# ── CACHE ──────────────────────────────────────────────────────────────────
@app.route('/api/cache', methods=['GET','POST'])
def cache_api():
    db = get_db()
    if request.method == 'GET':
        rows = db.execute("SELECT * FROM perf_cache ORDER BY fy DESC").fetchall()
        res  = []
        for r in rows:
            item = dict(r)
            item['record_count'] = db.execute("SELECT COUNT(*) FROM perf WHERE fy=?", (r['fy'],)).fetchone()[0]
            res.append(item)
        return jsonify(res)
    d  = request.json or {}
    fy = (d.get('fy') or '').strip()
    if not fy: return json_error('FY required')
    if not cal.valid_fy(fy):
        raise ApiError('bad_request', f"'{fy}' is not a valid FY (for example 2083-84)")
    now = datetime.datetime.now().isoformat()
    db.execute("INSERT OR IGNORE INTO perf_cache(fy,label,record_count,created_at,updated_at,locked) VALUES(?,?,?,?,?,?)",
               (fy, d.get('label', f"FY {fy}"), 0, now, now, 0))
    db.commit()
    log_audit('FY_CREATE', 'fy', fy, f'Created FY {fy}')
    return jsonify({'ok': True})


def _refuse_dataset_rows(db, rows):
    """C.10 E18: a bulk or whole-FY delete that would touch a dataset-fed row is
    refused as a whole, naming the datasets."""
    names = set()
    for r in rows:
        try:
            subs.assert_not_dataset_fed(db, row=r)
        except ApiError as e:
            names.add(e.details.get('dataset'))
    if names:
        raise ApiError('dataset_fed_cp', f"These results are filled from dataset(s) {', '.join(sorted(names))}; "
                       'nothing was deleted. Deactivate the dataset first, or narrow the selection.',
                       status=409, datasets=sorted(names))


def _whole_fy_delete(fy, drop_cache_row):
    """1.3 / 1.8 whole-FY rule shared by clear_cache, delete_cache and
    perf_bulk_delete_fy: fy.delete, an unlocked FY, a typed confirmation, a
    backup taken in the same request (abort if it fails) and an audit row."""
    db = get_db()
    row = db.execute("SELECT * FROM perf_cache WHERE fy=?", (fy,)).fetchone()
    if not row and drop_cache_row:
        raise ApiError('fy_not_found', f'FY {fy} not found')
    subs.assert_writable(db, fy, current_user())
    _refuse_dataset_rows(db, db.execute("SELECT * FROM main.perf WHERE fy=?", (fy,)).fetchall())
    require_confirm(fy)
    n = db.execute("SELECT COUNT(*) FROM perf WHERE fy=?", (fy,)).fetchone()[0]
    backup_id = take_backup('pre-delete', f'before deleting FY {fy} in {g.dept_code}')
    with atomic_with_master(db):
        subs.assert_writable(db, fy, current_user())
        db.execute("DELETE FROM main.perf WHERE fy=?", (fy,))
        if drop_cache_row:
            db.execute("DELETE FROM main.perf_cache WHERE fy=?", (fy,))
        else:
            subs.update_cache(db, fy)
        log_audit('FY_DELETE', 'fy', fy, f'Deleted {n} perf rows for FY {fy}', conn=db, dept_code=g.dept_code,
                  old={'rows': n}, new={'backup_id': backup_id}, reason=(request.get_json(silent=True) or {}).get('reason', ''))
    return {'deleted': n, 'fy': fy, 'backup_id': backup_id}


@app.route('/api/cache/<fy>/clear', methods=['POST'])
def clear_cache(fy):
    out = _whole_fy_delete(fy, drop_cache_row=False)
    out['cleared'] = True
    return jsonify(out)

@app.route('/api/cache/<fy>/lock', methods=['POST'])
def toggle_lock(fy):
    db  = get_db()
    row = db.execute("SELECT locked FROM perf_cache WHERE fy=?", (fy,)).fetchone()
    if not row: raise ApiError('fy_not_found', f'FY {fy} not found')
    d = request.get_json(silent=True) or {}
    reason = (d.get('reason') or '').strip()
    if not reason:
        raise ApiError('bad_request', 'A reason is required to lock or unlock an FY')
    want = d.get('locked')
    nl = (1 if want else 0) if want is not None else (0 if row['locked'] else 1)
    u = current_user() or {}
    now = datetime.datetime.now().isoformat(timespec='seconds')
    with atomic_with_master(db):
        db.execute("UPDATE main.perf_cache SET locked=?, locked_by=?, locked_at=?, lock_reason=? WHERE fy=?",
                   (nl, u.get('full_name', '') if nl else '', now if nl else '', reason if nl else '', fy))
        db.execute("INSERT INTO main.fy_lock_history(fy,locked,by_user,at,reason) VALUES(?,?,?,?,?)",
                   (fy, nl, u.get('full_name', ''), now, reason))
        log_audit('FY_LOCK' if nl else 'FY_UNLOCK', 'fy', fy, f"FY {fy} {'locked' if nl else 'unlocked'}: {reason}",
                  conn=db, dept_code=g.dept_code, old={'locked': row['locked']}, new={'locked': nl}, reason=reason)
    return jsonify({'locked': bool(nl), 'fy': fy})


@app.route('/api/cache/<fy>/lock_history')
def fy_lock_history(fy):
    db = get_db()
    return jsonify(R(db.execute("SELECT * FROM fy_lock_history WHERE fy=? ORDER BY id DESC", (fy,)).fetchall()))

@app.route('/api/cache/<fy>', methods=['DELETE'])
def delete_cache(fy):
    out = _whole_fy_delete(fy, drop_cache_row=True)
    return jsonify(out)

# ── PERF ───────────────────────────────────────────────────────────────────
def _num(v, default=0):
    try:
        return float(v) if v not in (None, '') else default
    except (TypeError, ValueError):
        raise ApiError('bad_request', f"'{v}' is not a number")


def _idem(d):
    key = request.headers.get('Idempotency-Key') or None
    return key, d


@app.route('/api/perf', methods=['GET','POST'])
def perf_api():
    db = get_db()
    if request.method == 'GET':
        q    = "SELECT * FROM perf WHERE 1=1"; args = []
        for p,c in [('fy','fy'),('emp_code','emp_code'),('emp_id','emp_id'),
                    ('mp_ref','mp_ref'),('bs_month','bs_month'),('quarter','quarter')]:
            if request.args.get(p): q += f" AND {c}=?"; args.append(request.args[p])
        return jsonify(R(db.execute(q+' ORDER BY fy DESC,bs_month', args).fetchall()))

    # 1.9: replace when the posted id exists (needs perf.edit), otherwise add
    d = request.json or {}
    existing = db.execute("SELECT * FROM perf WHERE id=?", (d['id'],)).fetchone() if d.get('id') else None
    mode = 'replace' if existing else 'add'
    key, body = _idem(d)
    res = subs.write_result(
        db, current_user(), emp_id=d.get('emp_id') or (existing['emp_id'] if existing else None),
        emp_code=d.get('emp_code'), cp_id=d.get('cp_id'), cp_ref=d.get('cp_ref') or (existing['cp_ref'] if existing else None),
        date=d.get('date') or d.get('entry_date') or None, fy=d.get('fy'), bs_month=d.get('bs_month'),
        total=d.get('total', 0), compliant=d.get('compliant', 0), actual_val=_num(d.get('actual_val'), None),
        unit=d.get('unit'), notes=d.get('notes', ''), status_override=d.get('status') if mode == 'replace' else None,
        mode=mode, metric=d.get('metric'), reason=d.get('reason', ''), idem_key=key, idem_body=body,
        master_path=MASTER_DB, source='perf_api')
    if mode == 'add':
        log_audit('PERF_ADD', 'perf', res['id'], f"{res['cp_ref']} {res['period_key']} +{d.get('total', 0)}",
                  dept_code=g.dept_code, new=res)
    return jsonify({'id': res['id'], **res})


@app.route('/api/perf/current')
def perf_current():
    """Quick Entry preview: the current monthly total for emp/CP/date."""
    db = get_db()
    emp = subs.find_employee(db, request.args.get('emp_id'), request.args.get('emp_code'))
    cp = subs.find_cp(db, request.args.get('cp_id'), request.args.get('cp_ref'))
    fy, month, _ = cal.resolve_period(request.args.get('date') or None, request.args.get('fy'), request.args.get('bs_month'))
    st = subs.lock_state(db, fy) or {}  # lock state is shown before anything is typed
    row = db.execute("SELECT * FROM perf WHERE emp_id=? AND cp_id=? AND period_key=?",
                     (emp['id'], cp['id'], cal.period_key(fy, month))).fetchone() if (emp and cp) else None
    return jsonify({'exists': bool(row), 'total': row['total'] if row else 0, 'compliant': row['compliant'] if row else 0,
                    'fy': fy, 'bs_month': month, 'period_key': cal.period_key(fy, month),
                    'locked': bool(st.get('locked')), 'locked_by': st.get('locked_by'), 'lock_reason': st.get('lock_reason')})


# ── QUICK PERF ENTRY ───────────────────────────────────────────────────────
@app.route('/api/perf/quick', methods=['POST'])
def perf_quick():
    d       = request.json or {}
    missing = validate_required(d, 'date', 'emp_code', 'cp_ref')
    if missing: return json_error(f"Required: {', '.join(missing)}")
    db  = get_db()
    total = int(_num(d.get('total'), 0))
    override = (d.get('status_override') or '').strip().upper()
    if d.get('mode') == 'percent' and not override:
        pct = _num(d.get('pct_achieved'), 0)
        if not (0 <= pct <= 100): return json_error('Percentage must be 0-100')
        compliant = round(total * pct / 100)
    else:
        compliant = int(_num(d.get('compliant'), 0))
    mode = 'replace' if d.get('overwrite') else 'add'
    key, body = _idem(d)
    res = subs.write_result(
        db, current_user(), emp_code=str(d['emp_code']).strip(), cp_ref=d['cp_ref'], date=d['date'],
        fy=d.get('fy') or None, bs_month=d.get('bs_month') or None, total=total, compliant=compliant,
        actual_val=_num(d.get('actual_val'), None), unit=d.get('unit'), notes=d.get('notes', ''),
        status_override=override or None, mode=mode, metric=d.get('metric'), reason=d.get('reason', ''),
        idem_key=key, idem_body=body, master_path=MASTER_DB, source='quick',
        draft=bool(d.get('draft')))
    if mode == 'add' and not res.get('replayed'):
        log_audit('PERF_ADD', 'perf', res['id'], f"{res['cp_ref']} {res['period_key']} +{total}",
                  dept_code=g.dept_code, new=res)
    return jsonify(res)


@app.route('/api/cascade_mpcp', methods=['GET'])
def cascade_mpcp():
    """Return all AUTO- generated MPs and their CPs for the cascade MP/CP tab."""
    db = get_db()
    mps = R(db.execute(
        "SELECT * FROM mps WHERE ref LIKE 'AUTO-%' ORDER BY ref"
    ).fetchall())
    result = []
    for mp in mps:
        cps = R(db.execute(
            "SELECT * FROM cps WHERE mp_id=? ORDER BY ref", (mp['id'],)
        ).fetchall())
        # find which employee owns this mp
        owners = R(db.execute(
            "SELECT e.id,e.name,e.emp_code,e.level,e.dept FROM employees e "
            "JOIN mp_owners o ON o.emp_id=e.id WHERE o.mp_id=?", (mp['id'],)
        ).fetchall())
        # find the cascade link that created it
        link = db.execute(
            "SELECT cl.*,e2.name as superior_name,e2.emp_code as superior_code "
            "FROM cascade_links cl "
            "JOIN employees e2 ON e2.id=cl.superior_emp_id "
            "WHERE cl.subordinate_mp_id=?", (mp['id'],)
        ).fetchone()
        result.append({
            **mp,
            'cps': cps,
            'owners': owners,
            'source_link': dict(link) if link else None
        })
    return jsonify(result)

@app.route('/api/perf/exceptions')
def perf_exceptions():
    """The results the scoring policy calls non-compliant, and the months nobody
    filed. Phase 2c: scored here rather than selected on the stored perf.status,
    which a later change to a CP's tolerance left stale until the next rescore.
    Each row carries its CP's direction, so the screen no longer has to guess it
    from the unit string — the guess the policy deleted."""
    db = get_db()
    fy = request.args.get('fy', '')
    names = _emp_attr(db, 'SELECT id, name FROM employees')
    rows = _scored_rows(db, [fy] if fy else _all_fys(db))
    out = []
    for r in sorted(rows, key=lambda r: (r.get('period_key') or ''), reverse=True):
        if r.get('status') not in (score.NC, score.MISSING):
            continue
        out.append({k: r.get(k) for k in (
            'id', 'fy', 'bs_month', 'period_key', 'emp_code', 'cp_ref', 'mp_ref', 'unit',
            'actual_val', 'target_val', 'direction', 'achievement_pct', 'score_pct',
            'status', 'reason')} | {'emp_name': names.get(r.get('emp_id'), ('',))[0]})
    # a CP that keeps failing *for one person*, not one that keeps going unfiled:
    # the months nobody filed are listed beside these and counted separately.
    # Keyed on the CP **and** the employee, because pooling the department's
    # failures under a cp_ref reported two people failing a CP once each as a
    # repeat, and one person failing it twice as the same thing. Whether a repeat
    # should mean *consecutive* periods rather than a tally over the year is
    # OD-I5 in MPCP_IMPROVEMENT_POLICY.md and is not decided here.
    repeat = collections.Counter(
        (r['cp_ref'], r['emp_code']) for r in out
        if r['cp_ref'] and r['emp_code'] and r['status'] == score.NC)
    names = {(r['cp_ref'], r['emp_code']): r['emp_name'] for r in out}
    nc = sum(1 for r in out if r['status'] == score.NC)
    return jsonify({'total_nc': nc, 'total_missing': len(out) - nc, 'exceptions': out[:50],
                    'repeat_failures': [
                        {'cp_ref': cp, 'emp_code': emp, 'emp_name': names.get((cp, emp), ''),
                         'count': n}
                        for (cp, emp), n in repeat.most_common() if n > 1]})


# ── THE REVIEW QUEUE AND ITS TRANSITIONS (Phase 3b, MPCP_WORKFLOW_POLICY.md 3) ─

#: what a queue row carries: what the Review screen puts on it, and nothing else
_QUEUE_FIELDS = ('id', 'fy', 'bs_month', 'period_key', 'emp_code', 'cp_ref', 'cp_title',
                 'unit', 'actual_val', 'target_val', 'score_pct', 'status', 'notes',
                 'wf_state', 'wf_actor', 'wf_at', 'wf_reason')


def _age_days(stamp):
    """Whole days since a lifecycle stamp, or None if there is none to count from.

    The server answers this so one clock decides it. How long a failure has waited
    is the number the head's dashboard watches, because under OD-W3 (b) an
    approval moves no figure and the queue is the only signal the review is real.
    """
    try:
        then = datetime.date.fromisoformat(str(stamp)[:10])
    except (TypeError, ValueError):
        return None
    return max((datetime.date.today() - then).days, 0)


def _queue_row(db, r, names, me, caps):
    """One scored result as the queue shows it, with the transitions this actor
    may make on it. The actions come from the rule itself rather than from the
    screen's idea of the rule, so a button that appears is a button that works."""
    return {k: r.get(k) for k in _QUEUE_FIELDS} | {
        'wf_state': r.get('wf_state') or wf.DEFAULT_STATE,
        'emp_name': names.get(r.get('emp_id'), ('',))[0],
        'age_days': _age_days(r.get('wf_at') or r.get('entry_date')),
        'overridden': bool(r.get('status_override')),
        # a reviewer may read the memo on a failure they review and not add to it:
        # attaching to someone else's result is putting words in their mouth
        'may_attach': bool((me and me == str(r.get('emp_id') or ''))
                           or {'perf.edit', 'perf.submit.any'} & caps),
        'actions': [a for a in wf.TRANSITIONS if wf.may(db, a, r, me, caps)]}


@app.route('/api/workflow/queue')
def workflow_queue():
    """What is waiting for me, and what has been sent back to me.

    Derived from the **current** verdict, never frozen at submission: a CP's
    tolerance can be edited or tools/rescore.py can run, and a filed result turns
    non-compliant — or stops being so — long afterwards (workflow policy 3.3).
    The rows are therefore scored here, through the engine every figure uses, and
    a row is in the queue when this actor may actually make a transition on it,
    which is asked of `workflow_service` rather than re-derived here.

    The reviewer's rows are read from `main.perf`: the staff view (OD6) shows a
    staff user only their own results, and a team lead cannot review failures
    they are not allowed to see (OD-W1 a). The widening is exactly the employees
    `reviewed_by` names and no others — see MPCP_WORKFLOW_POLICY.md OD-W8 for the
    broader question this deliberately does not answer.
    """
    db = get_db()
    u = current_user() or {}
    me = str(u.get('employee_id') or '')
    caps = perm.caps_for(u.get('role'))
    names = _emp_attr(db, 'SELECT id, name FROM employees')
    waiting, mine, seen = [], [], set()

    def add(rows, target):
        for r in rows:
            if r['id'] in seen:
                continue
            row = _queue_row(db, r, names, me, caps)
            if row['actions']:
                seen.add(r['id'])
                target.append(row)

    # `can.review` is the relationship, not the capability: staff hold perf.review
    # because a team lead is often a staff user, and someone who manages nobody
    # should be told that rather than shown an empty queue forever.
    reviewed = wf.reviewed_by(db, me) if 'perf.review' in caps else set()
    if reviewed:
        add(aggs.score(aggs.load(db, emp_ids=sorted(reviewed), table='main.perf',
                                 wf_states=(wf.SUBMITTED, wf.UNDER_REVIEW))), waiting)
    if 'perf.approve' in caps:
        # an approver is a department head, whom the staff view never covers, so
        # this reads the ordinary table and is bounded by the state instead
        add(aggs.score(aggs.load(db, wf_states=(wf.UNDER_REVIEW,))), waiting)
    if me:
        add(aggs.score(aggs.load(db, emp_ids=[me], wf_states=(wf.DRAFT, wf.REJECTED))), mine)

    # one query for every row's attachments, so a queue of failures says which
    # of them came with a memo without asking once per row
    attached = ev.listing(CFG, db, g.dept_code, [r['id'] for r in waiting + mine])
    for r in waiting + mine:
        r['evidence'] = len(attached.get(r['id'], ()))
    waiting.sort(key=lambda r: (-(r['age_days'] or 0), r['period_key'] or ''))
    mine.sort(key=lambda r: r['period_key'] or '', reverse=True)
    ages = [r['age_days'] for r in waiting if r['age_days'] is not None]
    return jsonify({
        'emp_id': me,
        'can': {'review': bool(reviewed), 'approve': 'perf.approve' in caps},
        'waiting_for_me': waiting, 'my_open': mine,
        'department': _dept_backlog(db, caps, request.args.get('fy')),
        'counts': {'waiting': len(waiting), 'my_open': len(mine),
                   'under_review': sum(1 for r in waiting if r['wf_state'] == wf.UNDER_REVIEW),
                   'sent_back': sum(1 for r in mine if r['wf_state'] == wf.REJECTED),
                   'oldest_days': max(ages) if ages else None}})


def _dept_backlog(db, caps, fy=None):
    """The department's unreviewed failures, for whoever may approve them (3d).

    A head's own queue is not this number. A failure nobody picked up sits at
    `submitted` under its team lead, so it is in that lead's queue and in no one
    else's — and OD-W3 (b) means an approval moves no figure, so how many
    failures are open and how long the oldest has waited is the **only** signal
    that the workflow is being used at all.

    One FY, because deriving it scores every row of that year. The personal
    queue above is bounded by the reviewed set instead and needs no such limit.
    """
    if 'perf.approve' not in caps:
        return None
    fy = fy or (_all_fys(db) or [None])[-1]
    if not fy:
        return None
    fails = [r for r in aggs.score(aggs.load(db, fys=[fy])) if wf.needs_review(r)]
    open_ = [r for r in fails if (r.get('wf_state') or wf.DEFAULT_STATE) != wf.APPROVED]
    ages = [a for a in (_age_days(r.get('wf_at') or r.get('entry_date')) for r in open_)
            if a is not None]
    return {'fy': fy, 'failures': len(fails), 'open': len(open_),
            'under_review': sum(1 for r in open_ if r.get('wf_state') == wf.UNDER_REVIEW),
            'oldest_days': max(ages) if ages else None}


#: what a department settles once and every deadline is counted from (OD-W5 a)
_WINDOW_FIELDS = ('submit_days', 'review_days')


def window_of(db):
    """The department's submission window, with the approved defaults behind it.

    Migration 0011 writes the row for every department, so the fallback is only
    for one deleted by hand: a department still has to answer "when was this
    due?", and the defaults the owner approved are a better answer than a crash.
    """
    row = db.execute('SELECT submit_days, review_days FROM dept_settings WHERE id=1').fetchone()
    return {k: int((row[k] if row and row[k] is not None else 10)) for k in _WINDOW_FIELDS}


@app.route('/api/workflow/window', methods=['GET', 'PUT'])
def workflow_window():
    """Read or set the department's submission window (workflow policy 3.6).

    Two numbers: a result is due `submit_days` after its period ends, and its
    review `review_days` after that. Changing them moves no figure and rewrites
    no result — what was late yesterday may be on time today, because "late" is
    derived from the window every time it is asked, never stored.
    """
    db = get_db()
    if request.method == 'GET':
        return jsonify(window_of(db))
    d = request.json or {}
    old = window_of(db)
    new = {}
    for k in _WINDOW_FIELDS:
        v = _num(d.get(k, old[k]), None)
        if v is None or v != int(v) or not 0 <= v <= 365:
            raise ApiError('bad_request', f'{k} must be a whole number of days from 0 to 365',
                           field=k, value=d.get(k))
        new[k] = int(v)
    u = current_user() or {}
    with atomic_with_master(db):
        db.execute('INSERT OR IGNORE INTO dept_settings(id) VALUES(1)')
        db.execute('UPDATE dept_settings SET submit_days=?, review_days=?, updated_at=?, '
                   'updated_by=? WHERE id=1',
                   (new['submit_days'], new['review_days'],
                    datetime.datetime.now().isoformat(timespec='seconds'),
                    u.get('full_name') or u.get('username') or ''))
        log_audit('WF_WINDOW', 'dept_settings', g.dept_code,
                  f"Submission window {old['submit_days']}/{old['review_days']} -> "
                  f"{new['submit_days']}/{new['review_days']} days",
                  conn=db, dept_code=g.dept_code, old=old, new=new,
                  reason=(d.get('reason') or ''))
    return jsonify(new)


#: how a bucket stands against its window. `filed_undated` is not a hedge: a
#: result written before the lifecycle existed has no filing stamp, and calling
#: it on time or late would be a claim the data cannot support.
ON_TIME, LATE, FILED_UNDATED, DUE, OVERDUE = (
    'on_time', 'late', 'filed_undated', 'due', 'overdue')


@app.route('/api/workflow/calendar')
def workflow_calendar():
    """What is owed, when it was due, and what that makes it (OD-W5 a).

    Every expected bucket for the FY, not only the ones with a result: what is
    *overdue* is precisely what is not there, and that is derivable for every
    row of history. Whether a result that does exist was filed late needs the
    moment it was filed, which only `wf_state`'s stamp records, so results that
    predate the lifecycle come back as `filed_undated` rather than as a guess.

    Staff see their own rows: `_scored_rows` and `assignments` are both scoped
    (OD6), and the expectation side has to be scoped too or a report names
    colleagues through their missing months.
    """
    db = get_db()
    fy = request.args.get('fy') or (_all_fys(db) or [None])[-1]
    if not fy:
        return jsonify({'fy': None, 'window': window_of(db), 'rows': [], 'counts': {}})
    win = window_of(db)
    emp = request.args.get('emp_id') or None
    scope = _read_scope()
    emps = [emp] if emp else None
    if scope is not None:
        emps = [e for e in (emps or scope) if e in scope] or [_NO_EMPLOYEE]
    rows = aggs.score(aggs.load(db, fys=[fy], emp_ids=emps))
    names = _emp_attr(db, 'SELECT id, name FROM employees')
    today = datetime.date.today()
    out = []
    for item in aggs.schedule(db, [fy], rows, emp_ids=emps):
        due = cal.period_end_ad(item['period_key']) + datetime.timedelta(days=win['submit_days'])
        res = item['result']
        filed = (res or {}).get('wf_at')
        filed_on = str(filed)[:10] if filed else None
        if res is None:
            state = OVERDUE if today > due else DUE
        elif not filed_on:
            state = FILED_UNDATED
        else:
            state = LATE if filed_on > due.isoformat() else ON_TIME
        out.append({
            'emp_code': item['emp_code'], 'emp_name': names.get(item['emp_id'], ('',))[0],
            'cp_ref': item['cp_ref'], 'mp_ref': item['mp_ref'], 'freq': item['freq'],
            'bucket': item['bucket'], 'bs_month': item['bs_month'], 'fy': item['fy'],
            'due': due.isoformat(), 'filed_on': filed_on, 'state': state,
            'days': (today - due).days if res is None else (
                (datetime.date.fromisoformat(filed_on) - due).days if filed_on else None),
            'id': (res or {}).get('id'), 'status': (res or {}).get('status'),
            'review_due': (due + datetime.timedelta(days=win['review_days'])).isoformat()})
    out.sort(key=lambda r: (r['due'], r['emp_code'] or '', r['cp_ref'] or ''))
    counts = collections.Counter(r['state'] for r in out)
    return jsonify({'fy': fy, 'window': win, 'rows': out,
                    'counts': {k: counts.get(k, 0)
                               for k in (OVERDUE, DUE, LATE, ON_TIME, FILED_UNDATED)}})


@app.route('/api/workflow/<pid>/<action>', methods=['POST'])
def workflow_transition(pid, action):
    """Make one lifecycle transition.

    The route is opened by the weakest of the five capabilities; which one *this*
    transition needs is in `workflow_service.TRANSITIONS`, and `assert_can`
    enforces it there together with the relationship. One place holds the rule,
    so the queue's buttons and this route cannot drift apart.

    The FY lock is respected as it is for every other write to `perf`. A locked
    year can therefore strand a result mid-review until it is unlocked, which is
    recorded as OD-W9 rather than decided here.
    """
    db = get_db()
    u = current_user() or {}
    me = str(u.get('employee_id') or '')
    caps = perm.caps_for(u.get('role'))
    # scored, never read off perf.status: whether this result needs review follows
    # the verdict it carries today, not the one it carried when it was filed
    rows = aggs.score(aggs.load(db, ids=[pid], table='main.perf'))
    if not rows:
        raise ApiError('not_found', f'Result {pid} not found')
    row = rows[0]
    reason = ((request.get_json(silent=True) or {}).get('reason') or '').strip()
    subs.assert_writable(db, row['fy'], u)
    with atomic_with_master(db):
        subs.assert_writable(db, row['fy'], u)
        rec = wf.apply(db, action, row, me, u.get('full_name') or u.get('username') or '',
                       caps, reason=reason)
        log_audit(f'WF_{action.upper()}', 'perf', pid,
                  f"{row['cp_ref']} {row['period_key']}: {rec['from']} -> {rec['to']}",
                  conn=db, dept_code=g.dept_code, old={'wf_state': rec['from']},
                  new={'wf_state': rec['to']}, reason=reason)
    return jsonify(rec)


# ── EVIDENCE ON A RESULT (Phase 3c-2, MPCP_WORKFLOW_POLICY.md 3.7) ──────────

def _perf_for_evidence(db, pid, write):
    """The result, and whether this actor may attach to or detach from it.

    Reading goes through `perf`, so a staff user is already limited to their own
    rows by the view (OD6) and a colleague's result is simply not found. Writing
    additionally needs to be their result, or the capability to edit anyone's —
    attaching a file to someone else's result is putting words in their mouth.
    """
    row = db.execute('SELECT id, emp_id, fy, cp_ref, period_key FROM perf WHERE id=?',
                     (pid,)).fetchone()
    if not row:
        raise ApiError('not_found', f'Result {pid} not found')
    if write:
        u = current_user() or {}
        mine = str(u.get('employee_id') or '') == str(row['emp_id'] or '')
        if not mine and not (perm.has('perf.edit', u) or perm.has('perf.submit.any', u)):
            raise ApiError('not_owner', 'You can only attach evidence to your own results')
        subs.assert_writable(db, row['fy'], u)
    return row


@app.route('/api/perf/<pid>/evidence', methods=['GET', 'POST'])
def perf_evidence(pid):
    """List or attach evidence. Optional on any result and required on none
    (OD-W6 a): a reviewer who wants it sends the result back asking for it, so
    this never blocks a write and no result is ever refused for want of a file."""
    db = get_db()
    row = _perf_for_evidence(db, pid, write=request.method == 'POST')
    if request.method == 'GET':
        return jsonify(ev.listing(CFG, db, g.dept_code, [pid]).get(pid, []))
    f = request.files.get('file')
    if not f:
        raise ApiError('bad_request', 'Attach a file under the field name "file"')
    u = current_user() or {}
    actor = u.get('full_name') or u.get('username') or ''
    with atomic_with_master(db):
        saved = ev.save(CFG, db, g.dept_code, pid, f.stream, f.filename, actor)
        log_audit('EVIDENCE_ADD', 'perf', pid,
                  f"{row['cp_ref']} {row['period_key']}: attached {saved['filename']}",
                  conn=db, dept_code=g.dept_code,
                  new={k: saved[k] for k in ('id', 'filename', 'size', 'sha256')})
    return jsonify({k: saved[k] for k in ('id', 'perf_id', 'filename', 'size', 'content_type',
                                          'uploaded_by', 'uploaded_at')} | {'present': True})


@app.route('/api/evidence/<eid>', methods=['GET', 'DELETE'])
def evidence_file(eid):
    """Download or remove one file.

    Always an attachment, never inline, and with nosniff: an uploaded document a
    browser renders in our origin would be a cross-site scripting hole, and the
    whitelist alone is not what makes handing these bytes back safe.
    """
    db = get_db()
    row = ev.find(db, eid)
    write = request.method == 'DELETE'
    _perf_for_evidence(db, row['perf_id'], write=write)
    path = ev.path_of(CFG, g.dept_code, row)
    if not write:
        if not os.path.exists(path):
            raise ApiError('not_found', f"{row['filename']} is recorded but its file is missing",
                           evidence_id=eid)
        resp = send_file(path, mimetype=row['content_type'] or 'application/octet-stream',
                         as_attachment=True, download_name=row['filename'])
        resp.headers['X-Content-Type-Options'] = 'nosniff'
        return resp
    u = current_user() or {}
    with atomic_with_master(db):
        ev.remove(CFG, db, g.dept_code, row, u.get('full_name') or u.get('username') or '')
        log_audit('EVIDENCE_DELETE', 'perf', row['perf_id'], f"Removed {row['filename']}",
                  conn=db, dept_code=g.dept_code,
                  old={k: row[k] for k in ('id', 'filename', 'size', 'sha256')},
                  reason=(request.get_json(silent=True) or {}).get('reason', ''))
    return jsonify({'ok': True})


# ── MPCP CREATOR (outline-builder publish) ──────────────────────────────────
@app.route('/api/mpcp/publish', methods=['POST'])
def mpcp_publish():
    """
    Accepts a flattened outline (roles -> mps -> cps) built in the MPCP Creator
    canvas and writes it into the SAME mps/cps/roles/cascade_links tables used
    everywhere else in the app. Reuses the existing ref-keyed upsert pattern
    (explicit insert, or update by ref) also used by the Excel imports, so
    re-publishing the same outline is idempotent. Never INSERT OR REPLACE.
    Nothing here is a new data model — it's the same rows, created a different way.
    """
    db = get_db()
    d = request.json or {}
    nodes = d.get('nodes', [])
    if not nodes:
        return json_error('No nodes to publish')

    created = {'roles': 0, 'mps': 0, 'cps': 0, 'cascade_links': 0}
    errors = []
    mp_ref_to_id = {}

    # Pass 1: roles + MPs (CPs may reference an MP created in this same batch)
    for n in nodes:
        try:
            if n.get('kind') == 'role':
                rid = n.get('id') or uid()
                code = (n.get('ref') or n.get('text','ROLE'))[:40]
                if db.execute("SELECT 1 FROM roles WHERE id=?", (rid,)).fetchone():
                    db.execute("UPDATE roles SET code=?,name=?,description=?,color=?,status=? WHERE id=?",
                               (code, n.get('text',''), n.get('description',''), n.get('color','#1d4ed8'),
                                n.get('status','active'), rid))
                else:
                    db.execute("INSERT INTO roles(id,code,name,description,color,status) VALUES(?,?,?,?,?,?)",
                               (rid, code, n.get('text',''), n.get('description',''), n.get('color','#1d4ed8'),
                                n.get('status','active')))
                created['roles'] += 1
            elif n.get('kind') == 'mp':
                ref = n.get('ref','').strip()
                if not ref: continue
                ex = db.execute("SELECT id FROM mps WHERE ref=? AND deleted_at IS NULL", (ref,)).fetchone()
                if ex:
                    mid = ex['id']
                    db.execute("UPDATE mps SET title=?,target=?,freq=?,kpi_c=?,kpi_nc=?,kpi_total=?,status=? WHERE id=?",
                               (n.get('text',''), n.get('target',''), n.get('freq','Monthly'),
                                n.get('kpi_c',0), n.get('kpi_nc',0), n.get('kpi_total',0), n.get('status','active'), mid))
                else:
                    mid = uid()
                    db.execute("INSERT INTO mps(id,ref,title,target,freq,kpi_c,kpi_nc,kpi_total,status) VALUES(?,?,?,?,?,?,?,?,?)",
                               (mid, ref, n.get('text',''), n.get('target',''), n.get('freq','Monthly'),
                                n.get('kpi_c',0), n.get('kpi_nc',0), n.get('kpi_total',0), n.get('status','active')))
                asg.snapshot(db, 'mp', mid, (current_user() or {}).get('username', ''), 'MPCP Creator publish')
                mp_ref_to_id[ref] = mid
                if n.get('role_id'):
                    db.execute("INSERT OR IGNORE INTO role_mps(role_id,mp_id) VALUES(?,?)", (n['role_id'], mid))
                created['mps'] += 1
        except Exception as e:
            errors.append(f"{n.get('kind')} '{n.get('text','')}': {e}")

    # Pass 2: CPs (now mp_ref_to_id is fully populated for this batch)
    code_map = {r['emp_code']: r['id'] for r in db.execute(
        "SELECT id, emp_code FROM employees WHERE emp_code IS NOT NULL AND deleted_at IS NULL")}
    for n in nodes:
        if n.get('kind') != 'cp': continue
        try:
            ref = n.get('ref','').strip()
            if not ref: continue
            mp_ref = n.get('parent_mp_ref','')
            mp_row = db.execute("SELECT id FROM mps WHERE ref=? AND deleted_at IS NULL", (mp_ref,)).fetchone()
            mp_id = mp_ref_to_id.get(mp_ref) or (mp_row['id'] if mp_row else '')
            defn = _cp_definition(n)
            ex = db.execute("SELECT id FROM cps WHERE ref=? AND deleted_at IS NULL", (ref,)).fetchone()
            cid = ex['id'] if ex else uid()
            _assert_mp_weights(db, mp_id, cid, ref, defn['weight'])
            if ex:
                db.execute("UPDATE cps SET title=?,target=?,freq=?,source=?,mp_id=?,status=?,metric_type=?,"
                           "direction=?,target_val=?,min_val=?,max_val=?,unit=?,tolerance_pct=?,weight=? WHERE id=?",
                           (n.get('text',''), n.get('target',''), n.get('freq','Daily'),
                            n.get('source',''), mp_id, n.get('status','active'), defn['metric_type'],
                            defn['direction'], defn['target_val'], defn['min_val'], defn['max_val'],
                            defn['unit'], defn['tolerance_pct'], defn['weight'], cid))
            else:
                db.execute("INSERT INTO cps(id,ref,title,target,freq,source,mp_id,status,metric_type,direction,"
                           "target_val,min_val,max_val,unit,tolerance_pct,weight) "
                           "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                           (cid, ref, n.get('text',''), n.get('target',''), n.get('freq','Daily'),
                            n.get('source',''), mp_id, n.get('status','active'), defn['metric_type'],
                            defn['direction'], defn['target_val'], defn['min_val'], defn['max_val'],
                            defn['unit'], defn['tolerance_pct'], defn['weight']))
            asg.snapshot(db, 'cp', cid, (current_user() or {}).get('username', ''), 'MPCP Creator publish')
            db.execute("DELETE FROM cp_owners WHERE cp_id=?", (cid,))
            owner_code = n.get('owner_code','')
            owner_eid = code_map.get(owner_code)
            if owner_eid:
                db.execute("INSERT OR IGNORE INTO cp_owners(cp_id,emp_id) VALUES(?,?)", (cid, owner_eid))
            created['cps'] += 1
        except Exception as e:
            errors.append(f"cp '{n.get('text','')}': {e}")

    db.commit()
    log_audit("MPCP_PUBLISH", "mpcp", "batch",
               f"Published {created['mps']} MP(s), {created['cps']} CP(s) via MPCP Creator")
    return jsonify({'ok': True, 'created': created, 'errors': errors})

@app.route('/api/mpcp/set_status', methods=['POST'])
def mpcp_set_status():
    """Close/reopen a Role, MP, or CP. Status only filters entry/dashboard views —
    never touches perf or cascade_links rows, per the 'always editable' requirement."""
    db = get_db()
    d = request.json or {}
    kind, rid, status = d.get('kind'), d.get('id'), d.get('status')
    if kind not in ('role', 'mp', 'cp') or not rid or status not in ('active', 'closed'):
        return json_error('kind must be role/mp/cp, status must be active/closed')
    table = {'role': 'roles', 'mp': 'mps', 'cp': 'cps'}[kind]
    db.execute(f"UPDATE {table} SET status=? WHERE id=?", (status, rid))
    db.commit()
    log_audit("MPCP_STATUS", kind, rid, f"Set status={status}")
    return jsonify({'ok': True})

# ── MPCP CREATOR: LOOKUP + EXPORT ─────────────────────────────────────────
@app.route('/api/hod/cascade_publish', methods=['POST'])
def hod_cascade_publish():
    """
    After HOD publishes an MPCP tree, this endpoint creates cascade_links
    for each HOD CP that has a 'delegate_to' employee set.
    It also creates/upserts the subordinate MP (mirroring the HOD CP)
    and assigns it to the delegate employee.

    Payload: { delegations: [{hod_cp_ref, delegate_emp_id}] }
    Returns: { created, skipped, errors }
    """
    db = get_db()
    d = request.json or {}
    delegations = d.get('delegations', [])
    hod = db.execute(
        "SELECT * FROM employees WHERE level=1 AND deleted_at IS NULL ORDER BY name LIMIT 1"
    ).fetchone()
    if not hod:
        return json_error('No HOD (level=1 employee) found in the system')

    created = 0
    skipped = 0
    errors  = []

    for item in delegations:
        cp_ref      = (item.get('hod_cp_ref') or '').strip()
        delegate_id = (item.get('delegate_emp_id') or '').strip()
        if not cp_ref or not delegate_id:
            skipped += 1
            continue

        cp = db.execute("SELECT * FROM cps WHERE ref=? AND deleted_at IS NULL", (cp_ref,)).fetchone()
        cp = dict(cp) if cp else None
        if not cp:
            errors.append(f"CP ref '{cp_ref}' not found — publish HOD tree first")
            continue

        delegate = db.execute("SELECT * FROM employees WHERE id=?", (delegate_id,)).fetchone()
        if not delegate:
            errors.append(f"Employee '{delegate_id}' not found")
            continue

        # Check if cascade link already exists for this cp→delegate pair
        existing_link = db.execute(
            "SELECT id, subordinate_mp_id FROM cascade_links WHERE superior_cp_id=? AND subordinate_emp_id=?",
            (cp['id'], delegate_id)
        ).fetchone()

        if existing_link:
            # Link exists — ensure the subordinate MP is still assigned to them
            sub_mp_id = existing_link['subordinate_mp_id']
            if sub_mp_id:
                db.execute("INSERT OR IGNORE INTO mp_owners(mp_id,emp_id) VALUES(?,?)", (sub_mp_id, delegate_id))
                db.execute("INSERT OR IGNORE INTO emp_mps(emp_id,mp_id) VALUES(?,?)", (delegate_id, sub_mp_id))
            skipped += 1
            continue

        # Create subordinate MP from HOD CP (mirrors the CP as an MP for the delegate)
        sub_ref   = f"HOD-DEL-{cp['ref']}"
        sub_title = cp['title'] or cp['ref']
        ex_mp = db.execute("SELECT id FROM mps WHERE ref=?", (sub_ref,)).fetchone()
        if ex_mp:
            sub_mp_id = ex_mp['id']
        else:
            sub_mp_id = uid()
            db.execute(
                "INSERT INTO mps(id,ref,title,target,freq,kpi_c,kpi_nc,kpi_total,status) VALUES(?,?,?,?,?,?,?,?,?)",
                (sub_mp_id, sub_ref, sub_title,
                 cp.get('target',''), cp.get('freq','Monthly'),
                 0, 0, 0, 'active')
            )

        # Assign subordinate MP to delegate employee
        db.execute("INSERT OR IGNORE INTO mp_owners(mp_id,emp_id) VALUES(?,?)", (sub_mp_id, delegate_id))
        db.execute("INSERT OR IGNORE INTO emp_mps(emp_id,mp_id) VALUES(?,?)", (delegate_id, sub_mp_id))

        # Create the cascade link: HOD CP → delegate employee → subordinate MP
        link_id = uid()
        db.execute(
            "INSERT INTO cascade_links(id,superior_emp_id,superior_cp_id,subordinate_emp_id,subordinate_mp_id,auto_created,created_at) VALUES(?,?,?,?,?,?,?)",
            (link_id, hod['id'], cp['id'], delegate_id, sub_mp_id, 1,
             datetime.datetime.now().isoformat())
        )
        created += 1

    db.commit()
    log_audit("HOD_CASCADE_PUBLISH", "cascade_links", "batch",
              f"HOD cascade: {created} links created, {skipped} skipped")
    return jsonify({'ok': True, 'created': created, 'skipped': skipped, 'errors': errors})


@app.route('/api/hod/rollup')
def hod_rollup():
    """
    Returns HOD-level rollup: for each HOD MP, aggregate compliance
    from all cascade-linked subordinate MPs/CPs across all employees.
    Used by the HOD dashboard to show true departmental performance.
    """
    db = get_db()
    fy = request.args.get('fy', '')
    hod = db.execute("SELECT * FROM employees WHERE level=1 ORDER BY name LIMIT 1").fetchone()
    if not hod:
        return jsonify({'hod': None, 'mp_rollups': []})

    # Get all HOD MPs with their direct CPs
    hod_mp_ids = [r['mp_id'] for r in db.execute(
        "SELECT mp_id FROM mp_owners WHERE emp_id=?", (hod['id'],)
    ).fetchall()]

    all_perf = _scored_rows(db, [fy] if fy else _all_fys(db))

    def perf_sum(rows):
        """Phase 2b: the policy figure. Was SUM(compliant)/SUM(total), the volume
        share, which let one high-volume CP decide a whole department (D10)."""
        return _figures(aggs.rolled(rows))

    mp_rollups = []
    for mid in hod_mp_ids:
        mp = db.execute("SELECT * FROM mps WHERE id=?", (mid,)).fetchone()
        if not mp: continue
        mp = dict(mp)

        # Direct CPs under this HOD MP
        direct_cps = R(db.execute("SELECT * FROM cps WHERE mp_id=?", (mid,)).fetchall())
        direct_perf = [p for p in all_perf if p.get('mp_ref') == mp['ref']]

        # Cascade-linked subordinate MPs (HOD CP → subordinate emp MP)
        cascade_rows = db.execute("""
            SELECT cl.*, e.name as sub_name, e.emp_code as sub_code,
                   sm.ref as sub_mp_ref, sm.title as sub_mp_title,
                   cp.ref as hod_cp_ref, cp.title as hod_cp_title
            FROM cascade_links cl
            JOIN employees e ON e.id = cl.subordinate_emp_id
            JOIN mps sm ON sm.id = cl.subordinate_mp_id
            JOIN cps cp ON cp.id = cl.superior_cp_id
            WHERE cp.mp_id=?
        """, (mid,)).fetchall()

        delegations = []
        for row in cascade_rows:
            row = dict(row)
            sub_perf = [p for p in all_perf if p.get('mp_ref') == row['sub_mp_ref']]
            sub_cps  = R(db.execute("SELECT * FROM cps WHERE mp_id=?", (row['subordinate_mp_id'],)).fetchall())
            row['perf_summary'] = perf_sum(sub_perf)
            row['sub_cp_count'] = len(sub_cps)
            delegations.append(row)

        mp['direct_perf']  = perf_sum(direct_perf)
        mp['direct_cps']   = direct_cps
        mp['delegations']  = delegations
        mp['cascade_count']= len(delegations)
        mp_rollups.append(mp)

    return jsonify({
        'hod': dict(hod),
        'fy':  fy,
        'mp_rollups': mp_rollups
    })


@app.route('/api/mpcp/lookup')
def mpcp_lookup():
    """Return existing roles, mps, cps, and employees for Creator dropdowns."""
    db = get_db()
    q = (request.args.get('q') or '').strip().lower()
    roles = [dict(r) for r in db.execute(
        "SELECT id, code, name FROM roles ORDER BY name").fetchall()]
    mps = [dict(r) for r in db.execute(
        "SELECT id, ref, title, target, freq FROM mps ORDER BY ref").fetchall()]
    cps = [dict(r) for r in db.execute(
        "SELECT id, ref, title, target, freq FROM cps ORDER BY ref").fetchall()]
    emps = [dict(r) for r in db.execute(
        "SELECT id, emp_code, name, level FROM employees ORDER BY name").fetchall()]
    if q:
        roles = [r for r in roles if q in (r.get('name') or '').lower() or q in (r.get('code') or '').lower()]
        mps   = [m for m in mps   if q in (m.get('ref') or '').lower() or q in (m.get('title') or '').lower()]
        cps   = [c for c in cps   if q in (c.get('ref') or '').lower() or q in (c.get('title') or '').lower()]
        emps  = [e for e in emps  if q in (e.get('name') or '').lower() or q in (e.get('emp_code') or '').lower()]
    return jsonify({'roles': roles, 'mps': mps, 'cps': cps, 'employees': emps})


def _compiled_mpcp_workbook(nodes):
    """Build an openpyxl workbook in the original Compiled MPCP 15-column format."""
    import openpyxl
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    from openpyxl.utils import get_column_letter

    HEADERS = ['Role','S.N.','Managing Points','UoM','MP-Ref','Target','Freq',
               'S.N.','Checking Points','UoM','CP-Ref','Target','CP Resp','Freq','Report Source']
    COL_W   = [18, 6, 38, 8, 14, 10, 10, 6, 38, 8, 14, 10, 16, 10, 16]

    hdr_fill = PatternFill('solid', fgColor='1F3864')
    hdr_font = Font(bold=True, color='FFFFFF', size=9)
    role_fill = PatternFill('solid', fgColor='D6E4F7')
    mp_fill   = PatternFill('solid', fgColor='EBF3FB')
    thin = Side(border_style='thin', color='AAAAAA')
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    wrap = Alignment(wrap_text=True, vertical='top')
    center = Alignment(horizontal='center', vertical='top')

    def _write_sheet(ws, sheet_nodes):
        ws.freeze_panes = 'A2'
        for ci, (h, w) in enumerate(zip(HEADERS, COL_W), 1):
            cell = ws.cell(1, ci, h)
            cell.font = hdr_font; cell.fill = hdr_fill
            cell.alignment = center; cell.border = border
            ws.column_dimensions[get_column_letter(ci)].width = w

        row = 2
        for rn in sheet_nodes:
            if rn.get('kind') != 'role': continue
            role_text = rn.get('text', '')
            for mi, mn in enumerate(rn.get('children', []), 1):
                if mn.get('kind') != 'mp': continue
                cps_list = [c for c in mn.get('children', []) if c.get('kind') == 'cp']
                if not cps_list:
                    cps_list = [{}]  # at least one blank CP row per MP
                mp_row_start = row
                for ci2, cn in enumerate(cps_list, 1):
                    sn_mp = f"{mi}" if ci2 == 1 else ''
                    role_cell_val = role_text if (mi == 1 and ci2 == 1) else ''
                    vals = [
                        role_cell_val,
                        sn_mp,
                        mn.get('text','') if ci2 == 1 else '',
                        mn.get('uom',''),
                        mn.get('ref','') if ci2 == 1 else '',
                        mn.get('target',''),
                        mn.get('freq',''),
                        f"{mi}.{ci2}",
                        cn.get('text',''),
                        cn.get('uom',''),
                        cn.get('ref',''),
                        cn.get('target',''),
                        cn.get('owner_name', cn.get('owner_code','')),
                        cn.get('freq',''),
                        cn.get('source',''),
                    ]
                    for col_i, v in enumerate(vals, 1):
                        cell = ws.cell(row, col_i, v)
                        cell.border = border; cell.alignment = wrap; cell.font = Font(size=9)
                        if col_i == 1: cell.fill = role_fill
                        elif col_i <= 7: cell.fill = mp_fill
                    ws.row_dimensions[row].height = 28
                    row += 1
                # Merge MP columns for rows spanning multiple CPs
                if len(cps_list) > 1:
                    for col_i in [1, 2, 3, 4, 5, 6, 7]:
                        ws.merge_cells(start_row=mp_row_start, start_column=col_i,
                                       end_row=row-1, end_column=col_i)
                        ws.cell(mp_row_start, col_i).alignment = Alignment(vertical='top', wrap_text=True)

    def _collect_owners(nodes):
        owners = {}
        def walk(ns):
            for n in ns:
                if n.get('kind') == 'cp':
                    code = n.get('owner_code','') or n.get('owner_name','')
                    name = n.get('owner_name','') or code
                    if code: owners[code] = name
                walk(n.get('children', []))
        walk(nodes)
        return owners

    wb = openpyxl.Workbook()
    # Master sheet
    ws_master = wb.active; ws_master.title = 'Master'
    _write_sheet(ws_master, nodes)

    # Per-owner sheets
    owners = _collect_owners(nodes)
    for code, name in owners.items():
        ws_name = (name or code)[:31]
        ws_p = wb.create_sheet(ws_name)
        # Filter tree to only CPs owned by this person
        filtered = []
        for rn in nodes:
            r_copy = dict(rn); r_copy['children'] = []
            for mn in rn.get('children', []):
                m_copy = dict(mn); m_copy['children'] = [
                    c for c in mn.get('children', [])
                    if (c.get('owner_code') or c.get('owner_name','')) == code
                ]
                if m_copy['children']:
                    r_copy['children'].append(m_copy)
            if r_copy['children']:
                filtered.append(r_copy)
        _write_sheet(ws_p, filtered)

    return wb


@app.route('/api/mpcp/export_draft', methods=['POST'])
def mpcp_export_draft():
    """Export the Creator draft (client-side tree) directly to Compiled MPCP Excel format."""
    if not HAS_OPENPYXL:
        return json_error('openpyxl not installed')
    d = request.json or {}
    nodes = d.get('nodes', [])
    if not nodes:
        return json_error('No nodes provided')
    wb = _compiled_mpcp_workbook(nodes)
    buf = io.BytesIO()
    wb.save(buf); buf.seek(0)
    return send_file(buf, mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                     as_attachment=True, download_name='MPCP_Draft_Export.xlsx')


@app.route('/api/mpcp/export_published')
def mpcp_export_published():
    """Export live published MPs/CPs from DB in Compiled MPCP format."""
    if not HAS_OPENPYXL:
        return json_error('openpyxl not installed')
    db = get_db()
    # Reconstruct tree from DB
    mps_rows = db.execute("SELECT id, ref, title AS text, target, freq FROM mps ORDER BY ref").fetchall()
    cps_rows  = db.execute("""
        SELECT c.id, c.ref, c.title AS text, c.target, c.freq, c.source, c.mp_id,
               e.emp_code AS owner_code, e.name AS owner_name
        FROM cps c
        LEFT JOIN cp_owners co ON co.cp_id = c.id
        LEFT JOIN employees e  ON e.id = co.owner_id
        ORDER BY c.ref
    """).fetchall()
    mp_map = {r['id']: dict(r, kind='mp', children=[]) for r in mps_rows}
    for r in cps_rows:
        cp = dict(r, kind='cp', children=[])
        if r['mp_id'] and r['mp_id'] in mp_map:
            mp_map[r['mp_id']]['children'].append(cp)
    nodes = [{'kind': 'role', 'text': 'All Published MPs/CPs', 'ref': 'ROOT',
               'children': list(mp_map.values())}]
    wb = _compiled_mpcp_workbook(nodes)
    buf = io.BytesIO()
    wb.save(buf); buf.seek(0)
    return send_file(buf, mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                     as_attachment=True, download_name='MPCP_Published_Export.xlsx')


@app.route('/api/mpcp/export_template')
def mpcp_export_template():
    """Return the blank MPCP Creator upload template Excel."""
    if not HAS_OPENPYXL:
        return json_error('openpyxl not installed')
    import openpyxl as _xl
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    from openpyxl.utils import get_column_letter

    DARK='0A0E1A'; HDR='1A1F30'; ROLE='1F253A'; MP='141828'
    RED='FF2D3A'; BLUE='2D9EFF'; GREEN='10DF8A'; AMB='FFB020'; MUT='6B7A9F'; TXT='F0F4FF'; TXT2='B8C4E0'; BDR='252B40'
    thin = Side(border_style='thin', color=BDR)
    bdr  = Border(left=thin, right=thin, top=thin, bottom=thin)
    def sc(ws,r,c,v,bg,fg,bold=False,sz=9,wrap=True,center=False):
        cell=ws.cell(r,c,v)
        cell.font=Font(name='Calibri',bold=bold,color=fg,size=sz)
        cell.fill=PatternFill('solid',fgColor=bg)
        cell.alignment=Alignment(wrap_text=wrap,vertical='center',horizontal='center' if center else 'left')
        cell.border=bdr; return cell

    wb = _xl.Workbook(); ws = wb.active; ws.title='MPCP_Upload'
    ws.sheet_view.showGridLines=False
    cols=[(1,1,'KIND',RED,RED),(2,2,'ROLE / OBJECTIVE',ROLE,AMB),(3,7,'MANAGING POINT ▶',HDR,BLUE),(8,14,'CHECKING POINT ▶',MP,GREEN)]
    for s1,s2,lbl,bg,fg in cols:
        if s1<s2: ws.merge_cells(start_row=1,start_column=s1,end_row=1,end_column=s2)
        c=ws.cell(1,s1,lbl); c.font=Font(name='Calibri',bold=True,color=fg,size=8); c.fill=PatternFill('solid',fgColor=bg)
        c.alignment=Alignment(horizontal='center',vertical='center'); c.border=bdr
        for ci in range(s1+1,s2+1): ws.cell(1,ci).fill=PatternFill('solid',fgColor=bg); ws.cell(1,ci).border=bdr
    hdrs=[('KIND',8,RED),('ROLE',42,AMB),('MP REF',14,BLUE),('MP TEXT',42,BLUE),('MP UOM',9,BLUE),('MP TARGET',12,BLUE),('MP FREQ',12,BLUE),
          ('CP REF',14,GREEN),('CP TEXT',42,GREEN),('CP UOM',9,GREEN),('CP TARGET',12,GREEN),('CP FREQ',12,GREEN),('OWNER NAME',22,AMB),('SOURCE',14,MUT)]
    for i,(h,w,fg) in enumerate(hdrs,1):
        c=ws.cell(2,i,h); c.font=Font(name='Calibri',bold=True,color=fg,size=8)
        c.fill=PatternFill('solid',fgColor=DARK); c.alignment=Alignment(horizontal='center',vertical='center',wrap_text=False); c.border=bdr
        ws.column_dimensions[get_column_letter(i)].width=w
    hints=['role/mp/cp or blank','Full objective description','Unique MP code','MP description','Days/%/Nos','e.g. 3 Days','Daily/Monthly',
           'Unique CP code','CP description','Days/%/Nos','e.g. 3 Days','Daily/Weekly','Name or emp code','Manual/System']
    for i,h in enumerate(hints,1):
        c=ws.cell(3,i,h); c.font=Font(name='Calibri',italic=True,color=MUT,size=7)
        c.fill=PatternFill('solid',fgColor=DARK); c.alignment=Alignment(horizontal='center',vertical='center'); c.border=bdr
    ws.row_dimensions[1].height=16; ws.row_dimensions[2].height=16; ws.row_dimensions[3].height=14
    sample=[
        ('role','Your Role / Objective Description','','','','','','','','','','','',''),
        ('mp','','HOD-MP-01','Managing Point Description','Days','3 Days','Monthly','','','','','','',''),
        ('cp','','','','','','','HOD-CP-01.01','Checking Point Description','Days','3 Days','Daily','Owner Name','Manual'),
        ('cp','','','','','','','HOD-CP-01.02','Another Checking Point','%','100%','Weekly','Owner Name','System'),
        ('mp','','HOD-MP-02','Second Managing Point','%','100%','Monthly','','','','','','',''),
        ('cp','','','','','','','HOD-CP-02.01','CP under second MP','Nos','1','Daily','Owner Name','System'),
        ('role','Second Role / Objective','','','','','','','','','','','',''),
        ('mp','','HOD-MP-03','Managing Point under second role','Days','15 Days','Fortnightly','','','','','','',''),
        ('cp','','','','','','','HOD-CP-03.01','CP description','Days','15 Days','Weekly','Owner Name','System'),
    ]
    bgs={'role':ROLE,'mp':HDR,'cp':MP}; fgmap={1:(RED,RED,GREEN),2:(AMB,DARK,DARK)}
    for ri,row in enumerate(sample,4):
        kind=row[0]; bg=bgs.get(kind,MP)
        for ci,val in enumerate(row,1):
            if ci==1: fg=RED if kind=='role' else (BLUE if kind=='mp' else GREEN); cbg=bg
            elif ci==2: fg=AMB; cbg=ROLE if kind=='role' else bg
            elif 3<=ci<=7: fg=BLUE if kind=='mp' else MUT; cbg=HDR if kind=='mp' else bg
            else: fg=GREEN if kind=='cp' else MUT; cbg=MP if kind=='cp' else bg
            if ci==13: fg=AMB
            c=ws.cell(ri,ci,val); c.font=Font(name='Calibri',bold=(ci==1),color=fg,size=9)
            c.fill=PatternFill('solid',fgColor=cbg); c.alignment=Alignment(wrap_text=True,vertical='top',horizontal='center' if ci==1 else 'left'); c.border=bdr
        ws.row_dimensions[ri].height=22 if kind=='cp' else 26
    note=ws.max_row+2
    c=ws.cell(note,1,'NOTE:'); c.font=Font(bold=True,color=RED,size=8); c.fill=PatternFill('solid',fgColor=DARK); c.border=bdr
    c2=ws.cell(note,2,'Delete sample rows 4+ and enter your own. Keep rows 1-3 (headers). KIND is optional — auto-detected. Upload via MPCP Creator → Upload Excel.')
    c2.font=Font(color=MUT,size=8,italic=True); c2.fill=PatternFill('solid',fgColor=DARK)
    c2.alignment=Alignment(wrap_text=True); c2.border=bdr
    ws.merge_cells(f'B{note}:N{note}'); ws.row_dimensions[note].height=28
    ws.freeze_panes='A4'
    buf=io.BytesIO(); wb.save(buf); buf.seek(0)
    return send_file(buf, mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                     as_attachment=True, download_name='MPCP_Creator_Template.xlsx')


@app.route('/api/mpcp/upload_excel', methods=['POST'])
def mpcp_upload_excel():
    """
    Parse a MPCP Creator upload Excel (flat format with kind/role/mp_ref/mp_text/
    mp_uom/mp_target/mp_freq/cp_ref/cp_text/cp_uom/cp_target/cp_freq/owner_name/source
    columns) and return structured nodes ready for preview or direct publish.

    The parser is intentionally forgiving:
      - kind column is inferred if blank (role row = role col filled + no mp_ref/cp_ref,
        mp row = mp_ref filled + no cp_ref, cp row = cp_ref filled)
      - Merged/carry-down handled by fill-forward on role and mp columns
      - Returns {nodes: [...], warnings: [...], stats: {roles, mps, cps}}
    """
    if not HAS_OPENPYXL:
        return json_error('openpyxl not installed on server')

    f = request.files.get('file')
    if not f:
        return json_error('No file uploaded')

    try:
        import openpyxl as _xl
        buf = io.BytesIO(f.read())
        wb = _xl.load_workbook(buf, data_only=True)
    except Exception as e:
        return json_error(f'Cannot open Excel file: {e}')

    # Find the upload sheet — prefer 'MPCP_Upload', else first non-Instructions sheet
    target_sheet = None
    for name in wb.sheetnames:
        if 'upload' in name.lower() or 'mpcp' in name.lower():
            target_sheet = wb[name]; break
    if target_sheet is None:
        target_sheet = wb[wb.sheetnames[0]]

    ws = target_sheet

    def cv(r, c):
        v = ws.cell(r, c).value
        return str(v).strip() if v is not None else ''

    # Detect header row — scan first 6 rows, pick the one with MOST recognised
    # field names. Handles two-row headers: row 1 = group labels, row 2 = fields.
    KNOWN_HEADERS = {
        'KIND','ROLE','ROLE / OBJECTIVE','ROLE/OBJECTIVE',
        'MP REF','MP_REF','MP TEXT','MP_TEXT','MANAGING POINTS','MANAGING POINT',
        'MP UOM','MP_UOM','UOM','MP TARGET','MP_TARGET','MP FREQ','MP_FREQ',
        'CP REF','CP_REF','CP TEXT','CP_TEXT','CHECKING POINTS','CHECKING POINT',
        'CP UOM','CP_UOM','CP TARGET','CP_TARGET','CP FREQ','CP_FREQ',
        'OWNER NAME','OWNER_NAME','OWNER','CP RESP','CP_RESP','SOURCE','REPORT SOURCE',
    }
    header_row = None; best_score = 0
    for r in range(1, 7):
        row_vals = [cv(r, c).upper().strip() for c in range(1, 16)]
        score = sum(1 for v in row_vals if v in KNOWN_HEADERS)
        if score > best_score:
            best_score = score; header_row = r
    if header_row is None or best_score == 0:
        return json_error('Could not find header row. Ensure the file has columns like MP TEXT, CP TEXT, OWNER NAME.')

    # Map column names → indices
    col_map = {}
    aliases = {
        'kind':['KIND'],'role':['ROLE','ROLE / OBJECTIVE','ROLE/OBJECTIVE'],
        'mp_ref':['MP REF','MP_REF','MP-REF','MPREF'],
        'mp_text':['MP TEXT','MP_TEXT','MANAGING POINTS','MANAGING POINT'],
        'mp_uom':['MP UOM','MP_UOM','UOM'],
        'mp_target':['MP TARGET','MP_TARGET'],
        'mp_freq':['MP FREQ','MP_FREQ'],
        'cp_ref':['CP REF','CP_REF','CP-REF','CPREF'],
        'cp_text':['CP TEXT','CP_TEXT','CHECKING POINTS','CHECKING POINT'],
        'cp_uom':['CP UOM','CP_UOM'],
        'cp_target':['CP TARGET','CP_TARGET'],
        'cp_freq':['CP FREQ','CP_FREQ'],
        'owner_name':['OWNER NAME','OWNER_NAME','OWNER','CP RESP','CP_RESP'],
        'source':['SOURCE','REPORT SOURCE'],
    }
    for c in range(1, 20):
        hdr = cv(header_row, c).upper().strip()
        for field, names in aliases.items():
            if hdr in names and field not in col_map:
                col_map[field] = c

    # mp_ref and cp_ref are OPTIONAL — system auto-generates them when absent
    has_mp_ref_col = 'mp_ref' in col_map
    has_cp_ref_col = 'cp_ref' in col_map

    # Minimum requirement: at least one of mp_text or cp_text must exist
    if 'mp_text' not in col_map and 'cp_text' not in col_map and 'role' not in col_map:
        return json_error(f'Cannot find usable columns. Need at least one of: MP TEXT, CP TEXT, ROLE. Found: {list(col_map.keys())}')

    # Auto-ref counters per module prefix
    _role_counter = [0]
    _mp_counters  = {}   # role_idx -> mp_count
    _cp_counters  = {}   # mp_ref  -> cp_count

    def _auto_mp_ref(role_idx, mp_uom_hint=''):
        _mp_counters.setdefault(role_idx, 0)
        _mp_counters[role_idx] += 1
        prefix = 'HOD-MP'
        return f'{prefix}-{role_idx:02d}.{_mp_counters[role_idx]:02d}'

    def _auto_cp_ref(mp_ref, cp_uom_hint=''):
        _cp_counters.setdefault(mp_ref, 0)
        _cp_counters[mp_ref] += 1
        return f'{mp_ref}-CP{_cp_counters[mp_ref]:02d}'

    SKIP_HINTS = {'role/mp/cp or blank','kind','hint','←','note','example','your role','[your','managing point description','[managing'}

    nodes = []
    warnings = []
    prev_role = ''; prev_role_idx = 0
    prev_mp_ref = ''; prev_mp_text = ''; prev_mp_uom = ''; prev_mp_target = ''; prev_mp_freq = ''
    seen_roles = {}; seen_mps = {}; seen_cps = {}
    stats = {'roles': 0, 'mps': 0, 'cps': 0, 'skipped': 0}
    skipped = []  # detailed skip log: [{row, reason, preview}]

    def get(row, field, default=''):
        c = col_map.get(field)
        return cv(row, c) if c else default

    for r in range(header_row + 1, ws.max_row + 1):
        row_vals = [cv(r, c) for c in range(1, 16)]
        if not any(row_vals): continue

        kind_raw = get(r, 'kind').lower().strip()
        role_col = get(r, 'role')
        mp_ref   = get(r, 'mp_ref')
        mp_text  = get(r, 'mp_text')
        mp_uom   = get(r, 'mp_uom')
        mp_tgt   = get(r, 'mp_target')
        mp_freq  = get(r, 'mp_freq') or 'Monthly'
        cp_ref   = get(r, 'cp_ref')
        cp_text  = get(r, 'cp_text')
        cp_uom   = get(r, 'cp_uom')
        cp_tgt   = get(r, 'cp_target')
        cp_freq  = get(r, 'cp_freq') or 'Daily'
        owner    = get(r, 'owner_name')
        source   = get(r, 'source')

        # Skip hint/placeholder rows
        all_text = ' '.join(filter(None,[kind_raw,role_col,mp_text,cp_text])).lower()
        if any(h in all_text for h in SKIP_HINTS):
            skipped.append({'row':r,'reason':'Header/hint row','preview':all_text[:60]})
            stats['skipped'] += 1; continue
        if not any([role_col,mp_ref,mp_text,cp_ref,cp_text]):
            skipped.append({'row':r,'reason':'Completely empty row','preview':''})
            stats['skipped'] += 1; continue

        # ── Infer kind ────────────────────────────────────────────────
        if not kind_raw:
            if role_col and not mp_text and not cp_text and not mp_ref and not cp_ref:
                kind_raw = 'role'
            elif mp_text and not cp_text:
                kind_raw = 'mp'
            elif cp_text and not mp_text:
                kind_raw = 'cp'
            elif mp_text and cp_text:
                # Both filled on same row — treat mp_text as context, cp_text as CP
                kind_raw = 'cp'
            elif mp_ref and not cp_ref:
                kind_raw = 'mp'
            elif cp_ref:
                kind_raw = 'cp'
            elif role_col:
                kind_raw = 'role'
            else:
                skipped.append({'row':r,'reason':'Cannot determine kind (role/mp/cp) — no text or ref found','preview':all_text[:60]})
                stats['skipped'] += 1; continue

        # Fill-forward role context
        if role_col: prev_role = role_col
        if mp_ref or mp_text:
            if mp_ref: prev_mp_ref = mp_ref
            if mp_text: prev_mp_text = mp_text
            if mp_uom: prev_mp_uom = mp_uom
            if mp_tgt: prev_mp_target = mp_tgt
            if mp_freq: prev_mp_freq = mp_freq

        if kind_raw == 'role':
            role_text = role_col or prev_role
            if not role_text: skipped.append({'row':r,'reason':'Role row has no text','preview':''}); stats['skipped'] += 1; continue
            if role_text not in seen_roles:
                _role_counter[0] += 1
                node = {'kind':'role','text':role_text,'ref':'','status':'active','children':[]}
                seen_roles[role_text] = (node, _role_counter[0])
                nodes.append(node)
                stats['roles'] += 1
            prev_role_idx = seen_roles[role_text][1]

        elif kind_raw == 'mp':
            text = mp_text or mp_ref
            if not text: skipped.append({'row':r,'reason':'MP row has no title text','preview':str(mp_ref)}); stats['skipped'] += 1; continue
            # Auto-generate ref if missing
            if not mp_ref:
                mp_ref = _auto_mp_ref(prev_role_idx, mp_uom)
                warnings.append(f'Row {r}: Auto-generated MP ref "{mp_ref}" for "{text[:40]}"')
            if mp_ref not in seen_mps:
                role_text = prev_role
                if role_text not in seen_roles:
                    _role_counter[0] += 1
                    rn = {'kind':'role','text':role_text or 'General','ref':'','status':'active','children':[]}
                    seen_roles[role_text] = (rn, _role_counter[0])
                    nodes.append(rn); stats['roles'] += 1
                prev_role_idx = seen_roles[role_text][1]
                mp_node = {'kind':'mp','ref':mp_ref,'text':text,'uom':mp_uom,'targetVal':mp_tgt,
                           'unit':'','freq':mp_freq,'status':'active','children':[]}
                seen_mps[mp_ref] = mp_node
                seen_roles[role_text][0]['children'].append(mp_node)
                stats['mps'] += 1
            prev_mp_ref = mp_ref

        elif kind_raw == 'cp':
            text = cp_text or cp_ref
            if not text: skipped.append({'row':r,'reason':'CP row has no description text','preview':str(cp_ref)}); stats['skipped'] += 1; continue
            # Determine parent MP — may come from same row's mp_text/mp_ref context
            if mp_text and mp_text != prev_mp_text:
                # Inline MP context on CP row — auto-create MP if not seen
                inline_mp_ref = mp_ref or _auto_mp_ref(prev_role_idx, mp_uom)
                if inline_mp_ref not in seen_mps:
                    role_text = prev_role
                    if role_text not in seen_roles:
                        _role_counter[0] += 1
                        rn = {'kind':'role','text':role_text or 'General','ref':'','status':'active','children':[]}
                        seen_roles[role_text] = (rn, _role_counter[0])
                        nodes.append(rn); stats['roles'] += 1
                    prev_role_idx = seen_roles[role_text][1]
                    mp_node = {'kind':'mp','ref':inline_mp_ref,'text':mp_text,'uom':mp_uom,
                               'targetVal':mp_tgt,'unit':'','freq':mp_freq,'status':'active','children':[]}
                    seen_mps[inline_mp_ref] = mp_node
                    seen_roles[role_text][0]['children'].append(mp_node)
                    stats['mps'] += 1
                    warnings.append(f'Row {r}: Auto-created MP "{inline_mp_ref}" from inline context')
                prev_mp_ref = inline_mp_ref
                prev_mp_text = mp_text

            parent_ref = prev_mp_ref
            # Auto-generate CP ref if missing
            if not cp_ref:
                cp_ref = _auto_cp_ref(parent_ref or 'ROOT', cp_uom)
                warnings.append(f'Row {r}: Auto-generated CP ref "{cp_ref}" for "{text[:40]}"')

            if cp_ref in seen_cps:
                existing = seen_cps[cp_ref]
                if owner and owner != existing.get('owner_name',''):
                    existing.setdefault('extra_owners',[]).append(owner)
                    warnings.append(f'Row {r}: CP {cp_ref} duplicate — added owner "{owner}"')
            else:
                # Auto-default owner from parent MP's owner when not specified in upload
                effective_owner = owner
                effective_owner_code = ''
                if not effective_owner and parent_ref and parent_ref in seen_mps:
                    parent_mp = seen_mps[parent_ref]
                    effective_owner = parent_mp.get('owner_name','')
                    effective_owner_code = parent_mp.get('owner_code','')
                    if effective_owner:
                        warnings.append(f'Row {r}: CP {cp_ref} owner defaulted to parent MP owner "{effective_owner}"')
                cp_node = {'kind':'cp','ref':cp_ref,'text':text,'uom':cp_uom,'targetVal':cp_tgt,
                           'unit':'','freq':cp_freq,'owner_name':effective_owner,'owner_code':effective_owner_code,
                           'source':source,'parent_mp_ref':parent_ref,'status':'active','children':[]}
                seen_cps[cp_ref] = cp_node
                if parent_ref and parent_ref in seen_mps:
                    seen_mps[parent_ref]['children'].append(cp_node)
                elif nodes and nodes[-1]['children']:
                    nodes[-1]['children'][-1]['children'].append(cp_node)
                    warnings.append(f'Row {r}: CP {cp_ref} attached to last MP (no explicit parent)')
                else:
                    warnings.append(f'Row {r}: CP {cp_ref} orphaned — no parent MP found')
                stats['cps'] += 1
        else:
            skipped.append({'row':r,'reason':f'Unrecognised kind value: "{kind_raw}"','preview':all_text[:60]})
            stats['skipped'] += 1

        # keep seen_roles consistent for fill-forward
        if kind_raw in ('mp','cp') and prev_role in seen_roles:
            prev_role_idx = seen_roles[prev_role][1]

    if not nodes:
        return json_error('No valid data found. Check that MP TEXT or CP TEXT columns have content.')

    return jsonify({'ok': True, 'nodes': nodes, 'warnings': warnings, 'skipped': skipped, 'stats': stats})





# ── ORG TREE ──────────────────────────────────────────────────────────────
@app.route('/api/perf/simple_template')
def perf_simple_template():
    """Generate a rich Excel template pre-filled with real employees & CPs from DB."""
    db   = get_db()
    emps = db.execute("SELECT emp_code, name FROM employees ORDER BY emp_code").fetchall()
    cps  = db.execute("SELECT ref, title, target FROM cps WHERE status='active' OR status IS NULL ORDER BY ref").fetchall()

    if not HAS_OPENPYXL:
        # Fallback to CSV if openpyxl not installed
        out = io.StringIO()
        w   = csv.writer(out)
        w.writerow(['Date','Emp_Code','CP_Ref','Total','Compliant','Actual_Val','Notes'])
        for e in emps[:3]:
            for c in cps[:2]:
                w.writerow([datetime.date.today().isoformat(), e['emp_code'], c['ref'], '', '', '', ''])
        out.seek(0)
        return send_file(io.BytesIO(out.getvalue().encode()), mimetype='text/csv',
                         as_attachment=True, download_name='MPCP_Simple_Template.csv')

    wb = openpyxl.Workbook()

    # ── Sheet 1: Data Entry ─────────────────────────────────────────────
    ws = wb.active
    ws.title = 'Performance Data'

    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    from openpyxl.utils  import get_column_letter
    from openpyxl.worksheet.datavalidation import DataValidation

    HDR_FILL = PatternFill('solid', fgColor='0A1628')
    HDR_FONT = Font(color='FFFFFF', bold=True, size=11)
    INFO_FILL = PatternFill('solid', fgColor='DBEAFE')
    INFO_FONT = Font(color='1E3A8A', size=10)
    REQ_FILL  = PatternFill('solid', fgColor='FEF9C3')
    thin = Side(style='thin', color='CBD5E1')
    border = Border(left=thin, right=thin, top=thin, bottom=thin)

    headers = ['Date *', 'Emp_Code *', 'CP_Ref *', 'Total *', 'Compliant *', 'Actual_Val', 'Notes']
    col_widths = [14, 16, 20, 10, 12, 13, 30]

    # Title row
    ws.merge_cells('A1:G1')
    ws['A1'] = '⚡ MPCP Performance Upload Template  —  Fill Date · Emp_Code · CP_Ref · Total · Compliant. Everything else is auto-calculated on import.'
    ws['A1'].font      = Font(bold=True, color='1E3A8A', size=11)
    ws['A1'].fill      = INFO_FILL
    ws['A1'].alignment = Alignment(horizontal='left', vertical='center', wrap_text=True)
    ws.row_dimensions[1].height = 32

    # Header row
    for col_idx, (hdr, width) in enumerate(zip(headers, col_widths), 1):
        cell = ws.cell(row=2, column=col_idx, value=hdr)
        cell.font      = HDR_FONT
        cell.fill      = HDR_FILL
        cell.alignment = Alignment(horizontal='center', vertical='center')
        cell.border    = border
        ws.column_dimensions[get_column_letter(col_idx)].width = width

    # Hint row
    hints = [
        'YYYY-MM-DD  e.g. 2025-07-16',
        'Employee code  (see Emp List sheet)',
        'CP reference  (see CP List sheet)',
        'Total units done this period',
        'How many were compliant/on-time',
        'Actual measured value (optional)',
        'Optional remarks'
    ]
    for col_idx, hint in enumerate(hints, 1):
        cell = ws.cell(row=3, column=col_idx, value=hint)
        cell.font      = Font(color='6B7A99', italic=True, size=9)
        cell.fill      = PatternFill('solid', fgColor='F8FAFC')
        cell.alignment = Alignment(horizontal='left', vertical='center')
        cell.border    = border
    ws.row_dimensions[3].height = 18

    # Sample rows using real data
    today = datetime.date.today().isoformat()
    sample_rows = []
    for e in emps[:3]:
        for c in cps[:2]:
            sample_rows.append([today, e['emp_code'], c['ref'], 100, 95, '', ''])
    if not sample_rows:
        sample_rows = [[today, 'EMP-001', 'CP-REF', 100, 95, '', '']]

    for row_idx, row_data in enumerate(sample_rows, 4):
        for col_idx, val in enumerate(row_data, 1):
            cell = ws.cell(row=row_idx, column=col_idx, value=val)
            cell.alignment = Alignment(horizontal='left', vertical='center')
            cell.border    = border
            if col_idx <= 5:
                cell.fill = REQ_FILL
        ws.row_dimensions[row_idx].height = 16

    # Blank data rows (rows 4+sample to 53)
    start_blank = 4 + len(sample_rows)
    for row_idx in range(start_blank, 54):
        for col_idx in range(1, 8):
            cell = ws.cell(row=row_idx, column=col_idx, value='')
            cell.alignment = Alignment(horizontal='left', vertical='center')
            cell.border    = border
            if col_idx <= 5:
                cell.fill = REQ_FILL

    # Data validation for Emp_Code column (col B = 2)
    if emps:
        emp_codes = ','.join(f'"{e["emp_code"]}"' for e in emps[:50])
        dv_emp = DataValidation(type='list', formula1=f'"{emp_codes}"', allow_blank=True,
                                showDropDown=False, showErrorMessage=True,
                                error='Use an employee code from the Emp List sheet',
                                errorTitle='Invalid Employee Code')
        ws.add_data_validation(dv_emp)
        dv_emp.sqref = f'B4:B200'

    # Data validation for CP_Ref column (col C = 3)
    if cps:
        cp_refs = ','.join(f'"{c["ref"]}"' for c in cps[:50])
        dv_cp = DataValidation(type='list', formula1=f'"{cp_refs}"', allow_blank=True,
                               showDropDown=False, showErrorMessage=True,
                               error='Use a CP reference from the CP List sheet',
                               errorTitle='Invalid CP Reference')
        ws.add_data_validation(dv_cp)
        dv_cp.sqref = f'C4:C200'

    ws.freeze_panes = 'A4'

    # ── Sheet 2: Employee List ──────────────────────────────────────────
    ws2 = wb.create_sheet('Emp List')
    ws2.column_dimensions['A'].width = 14
    ws2.column_dimensions['B'].width = 30
    ws2.cell(1,1,'Emp_Code').font = Font(bold=True); ws2.cell(1,1).fill = HDR_FILL; ws2.cell(1,1).font = HDR_FONT
    ws2.cell(1,2,'Name').font     = HDR_FONT;        ws2.cell(1,2).fill = HDR_FILL; ws2.cell(1,2).font = HDR_FONT
    for i, e in enumerate(emps, 2):
        ws2.cell(i, 1, e['emp_code'])
        ws2.cell(i, 2, e['name'])

    # ── Sheet 3: CP List ───────────────────────────────────────────────
    ws3 = wb.create_sheet('CP List')
    ws3.column_dimensions['A'].width = 20
    ws3.column_dimensions['B'].width = 50
    ws3.column_dimensions['C'].width = 16
    for col, hdr in enumerate(['CP_Ref','Title','Target'], 1):
        c = ws3.cell(1, col, hdr); c.fill = HDR_FILL; c.font = HDR_FONT
    for i, c in enumerate(cps, 2):
        ws3.cell(i, 1, c['ref'])
        ws3.cell(i, 2, c['title'])
        ws3.cell(i, 3, c['target'] or '')

    buf = io.BytesIO()
    wb.save(buf); buf.seek(0)
    return send_file(buf, mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                     as_attachment=True, download_name='MPCP_Upload_Template.xlsx')


@app.route('/api/perf/template')
def perf_template():
    out = io.StringIO(); w = csv.writer(out); w.writerow(PHDR)
    for s in [
        ["2081-82","Shrawan","EMP-002","HODL-1","LM-VEH-1","Vehicle Border Tracking",410,398,12,97.07,2.93,100,97,"%","C","All tracked"],
        ["2081-82","Shrawan","EMP-002","HODL-1","LM-VEH-2-B","CC within 3 Days",410,390,20,95.12,4.88,3,2.6,"Days","C","On track"],
        ["2081-82","Bhadra","EMP-004","HODL-3","LM-VEH-5-A","Registration 15 Days",380,370,10,97.37,2.63,15,13,"Days","C","Improved"],
    ]: w.writerow(s)
    out.seek(0)
    return send_file(io.BytesIO(out.getvalue().encode()), mimetype='text/csv',
                     as_attachment=True, download_name='MPCP_Perf_Template.csv')


@app.route('/api/perf/export')
def export_perf():
    db = get_db(); fy = request.args.get('fy')
    q  = "SELECT p.*,e.name as emp_name FROM perf p LEFT JOIN employees e ON p.emp_id=e.id"
    args = []
    if fy: q += " WHERE p.fy=?"; args.append(fy)
    rows = db.execute(q+' ORDER BY p.fy DESC,p.bs_month', args).fetchall()
    out  = io.StringIO(); w = csv.writer(out)
    w.writerow(['FY','BS_Month','Quarter','Emp_Code','Emp_Name','MP_Ref','CP_Ref','Metric',
                'Total','Compliant','Non_Compliant','Pct_Compliant','Pct_NC',
                'Target_Val','Actual_Val','Unit','Status','Notes'])
    for r in rows:
        w.writerow([r['fy'],r['bs_month'],r['quarter'],r['emp_code'],r['emp_name'] or '',
                    r['mp_ref'],r['cp_ref'],r['metric'],r['total'],r['compliant'],r['non_compliant'],
                    r['pct_compliant'],r['pct_nc'],r['target_val'],r['actual_val'],r['unit'],r['status'],r['notes']])
    out.seek(0)
    return send_file(io.BytesIO(out.getvalue().encode()), mimetype='text/csv',
                     as_attachment=True, download_name=f'MPCP_Perf_{fy or "All"}.csv')


def _row_outcome(outcomes, n, key, outcome, reason=''):
    outcomes.append({'row': n, 'key': key, 'outcome': outcome, 'reason': reason})


def _import_summary(outcomes, extra=None):
    c = {k: sum(1 for o in outcomes if o['outcome'] == k) for k in ('added', 'replaced', 'skipped', 'rejected')}
    out = {'imported': c['added'] + c['replaced'], **c, 'rows': outcomes,
           'errors': [f"Row {o['row']}: {o['reason']}" for o in outcomes if o['outcome'] == 'rejected'][:20]}
    out.update(extra or {})
    return out


@app.route('/api/perf/import', methods=['POST'])
def import_perf():
    """Keeps today's skip-existing behaviour: a row whose key already exists is
    skipped ("skipped: exists"), never overwritten. One transaction per file
    (DM-1a): rejected rows are reported and skipped, the rest commit together with
    the audit row; an unexpected error writes nothing."""
    f = request.files.get('file')
    if not f: return json_error('No file')
    text   = f.read().decode('utf-8-sig')
    rows   = list(csv.DictReader(io.StringIO(text)))
    _row_cap(len(rows))
    db     = get_db()
    u = current_user()
    outcomes, fys = [], set()
    with atomic_with_master(db):
        for i, row in enumerate(rows, 2):
            fy = str(row.get('FY','') or row.get('fy','')).strip()
            if not fy: continue
            ec  = str(row.get('Emp_Code','') or row.get('emp_code','')).strip()
            cpr = str(row.get('CP_Ref','') or row.get('cp_ref','') or '').strip()
            key = f"{ec}/{cpr}/{fy}/{row.get('BS_Month','') or row.get('bs_month','')}"
            try:
                st = str(row.get('Status','') or '').strip().upper()
                w = subs.check_write(
                    db, u, emp_code=ec, cp_ref=cpr, fy=fy, bs_month=row.get('BS_Month','') or row.get('bs_month',''),
                    total=_num(row.get('Total')), compliant=_num(row.get('Compliant')),
                    actual_val=_num(row.get('Actual_Val') or row.get('actual_val'), None), unit=row.get('Unit') or None,
                    metric=row.get('Metric') or None, mode='skip', source='import')
                res, _ = subs._upsert_perf(db, w, str(row.get('Notes','') or ''))
                if res.get('skipped'):
                    _row_outcome(outcomes, i, key, 'skipped', 'exists')
                else:
                    fys.add(w['fy'])
                    _row_outcome(outcomes, i, key, 'added', 'status recomputed' if st in ('C', 'NC', 'NA') else '')
            except ApiError as e:
                _row_outcome(outcomes, i, key, 'rejected', e.detail)
        for fy_ in sorted(fys):
            subs.update_cache(db, fy_)
        out = _import_summary(outcomes)
        log_audit('PERF_IMPORT', 'perf', 'batch', f"import_perf: {out['added']} added, {out['skipped']} skipped, "
                  f"{out['rejected']} rejected", conn=db, dept_code=g.dept_code)
    return jsonify(out)

# ── PERF RECORD EDIT / DELETE ─────────────────────────────────────────────
@app.route('/api/perf/<pid>', methods=['PUT','DELETE'])
def perf_record(pid):
    db = get_db()
    row = db.execute("SELECT * FROM perf WHERE id=?", (pid,)).fetchone()
    if not row:
        raise ApiError('not_found', f'Result {pid} not found')
    old = dict(row)
    subs.assert_not_dataset_fed(db, row=row)
    if request.method == 'DELETE':
        subs.assert_writable(db, old['fy'], current_user())
        with atomic_with_master(db):
            subs.assert_writable(db, old['fy'], current_user())
            db.execute("DELETE FROM main.perf WHERE id=?", (pid,))
            subs.update_cache(db, old['fy'])
            log_audit('PERF_DELETE', 'perf', pid, f"Deleted {old['cp_ref']} {old['fy']} {old['bs_month']}",
                      conn=db, dept_code=g.dept_code, old=old,
                      reason=(request.get_json(silent=True) or {}).get('reason', ''))
        return jsonify({'ok': True})
    # PUT = replace (perf.edit). If fy, month, employee or CP changes, both FYs
    # are checked and the move plus its audit happen in one transaction.
    d = request.json or {}
    new_fy = d.get('fy') or old['fy']
    month = norm_month(d.get('bs_month') or old['bs_month'])
    if not month:
        raise ApiError('bad_request', f"Unknown BS month '{d.get('bs_month')}'")
    if not cal.valid_fy(new_fy):
        raise ApiError('bad_request', f"'{new_fy}' is not a valid FY")
    emp = subs.find_employee(db, d.get('emp_id') or (None if d.get('emp_code') else old['emp_id']), d.get('emp_code'))
    cp = subs.find_cp(db, d.get('cp_id') or (None if d.get('cp_ref') else old['cp_id']), d.get('cp_ref'))
    if not emp: raise ApiError('emp_not_found', 'Employee not found')
    if not cp: raise ApiError('cp_not_found', 'CP not found')
    subs.assert_not_dataset_fed(db, cp['id'])
    for fy_ in {old['fy'], new_fy}:
        subs.assert_writable(db, fy_, current_user())
    tot = int(_num(d.get('total', old['total']))); comp = int(_num(d.get('compliant', old['compliant'])))
    if comp > tot: raise ApiError('bad_request', f'Compliant ({comp}) cannot exceed total ({tot})')
    nc = tot - comp
    pkey = cal.period_key(new_fy, month)
    # Phase 2c: this route wrote the status and the target by hand, which made it a
    # second scoring path. It carried the old row's status forward, so a row the
    # policy had not scored could not be edited at all. An explicit C/NC/NA is still
    # an override; everything else is the service's verdict on the actual.
    override = (d.get('status') or '').strip().upper()
    if override and override not in ('C', 'NC', 'NA'):
        raise ApiError('bad_request', 'Status must be C, NC or NA')
    actual = _num(d.get('actual_val', old['actual_val']), None)
    scored = score.score_row(actual, {k: cp[k] for k in score.CP_FIELDS})
    # OD-S8: record which of the two decided it, so a rescore keeps a person's call
    status_override = override or old['status_override']
    status = status_override or scored['status']
    with atomic_with_master(db):
        for fy_ in {old['fy'], new_fy}:
            subs.assert_writable(db, fy_, current_user())
        clash = db.execute("SELECT id FROM main.perf WHERE emp_id=? AND cp_id=? AND period_key=? AND id<>?",
                           (emp['id'], cp['id'], pkey, pid)).fetchone()
        if clash:
            raise ApiError('duplicate_key', f"A result already exists for {emp['emp_code']} / {cp['ref']} / {pkey}",
                           existing_id=clash['id'])
        db.execute("""UPDATE main.perf SET fy=?,bs_month=?,quarter=?,emp_id=?,emp_code=?,mp_ref=?,cp_ref=?,cp_id=?,
                      period_key=?,metric=?,total=?,compliant=?,non_compliant=?,pct_compliant=?,pct_nc=?,
                      target_val=?,actual_val=?,unit=?,status=?,notes=?,source='manual',
                      achievement_pct=?,score_pct=?,status_override=? WHERE id=?""",
                   (new_fy, month, bs_q(month), emp['id'], emp['emp_code'] or '', d.get('mp_ref', old['mp_ref']),
                    cp['ref'], cp['id'], pkey, d.get('metric', old['metric']), tot, comp, nc,
                    round(comp / tot * 100, 2) if tot else 0, round(nc / tot * 100, 2) if tot else 0,
                    cp['target_val'], actual, cp['unit'] or d.get('unit', old['unit']), status,
                    d.get('notes', old['notes']), scored['achievement_pct'], scored['score_pct'],
                    status_override, pid))
        for fy_ in {old['fy'], new_fy}:
            subs.update_cache(db, fy_)
        new = dict(db.execute("SELECT * FROM main.perf WHERE id=?", (pid,)).fetchone())
        if old['fy'] != new_fy or old['period_key'] != pkey:
            log_audit('PERF_MOVE_OUT', 'perf', pid, f"Moved from {old['period_key']}", conn=db, dept_code=g.dept_code,
                      old=old, new={'period_key': pkey}, reason=d.get('reason', ''))
            log_audit('PERF_MOVE_IN', 'perf', pid, f"Moved to {pkey}", conn=db, dept_code=g.dept_code,
                      old={'period_key': old['period_key']}, new=new, reason=d.get('reason', ''))
        else:
            log_audit('PERF_REPLACE', 'perf', pid, f"Edited {cp['ref']} {pkey}", conn=db, dept_code=g.dept_code,
                      old=old, new=new, reason=d.get('reason', ''))
    return jsonify({'ok': True})

# ── report figures (Phase 2b, MPCP_SCORING_POLICY.md 3.3 and 3.7) ───────────
#
# Every report goes through these two helpers. No endpoint computes a percentage
# of its own any more: the volume formula SUM(compliant)/SUM(total) and the status
# share COUNT(status='C')/COUNT(*) disagreed, so one employee showed two different
# figures on two screens (D10).

#: an emp_id no row can have, so an out-of-scope request returns nothing rather
#: than falling back to an unfiltered query
_NO_EMPLOYEE = '\x00 out of scope'


def _read_scope():
    """The employee ids the signed-in user may see, or None for all (OD6).

    get_db() enforces this for `perf` with a TEMP VIEW, so anything selecting from
    perf is already scoped. The expectation side of a report reads cp_assignments,
    which no view covers, so it has to be applied here too — otherwise a staff
    report names colleagues through their missing months.
    """
    user = current_user() or {}
    if perm.system_role(user.get('role')) != 'staff':
        return None
    return [str(user.get('employee_id') or _NO_EMPLOYEE)]


def _scored_rows(db, fys, emp_ids=None, cp_ids=None, missing=True):
    scope = _read_scope()
    if scope is not None:
        allowed = [e for e in emp_ids if e in scope] if emp_ids else list(scope)
        emp_ids = allowed or [_NO_EMPLOYEE]
    rows = aggs.score(aggs.load(db, fys=fys, emp_ids=emp_ids, cp_ids=cp_ids))
    return (aggs.with_missing(db, rows, fys, emp_ids, cp_ids)
            if missing and fys else rows)


def _all_fys(db):
    """Every FY the department can report on.

    An unfiltered report has to name its years, because what is *missing* can
    only be derived per FY: with no FY list `_scored_rows` returns the rows that
    exist and nothing about the ones that do not, so every figure comes back at a
    100 % submission rate (policy 3.3). FYs registered in `perf_cache` count even
    with no results in them — that is precisely the year that owes twelve months.
    """
    fys = {r[0] for r in db.execute('SELECT DISTINCT fy FROM perf') if r[0]}
    fys |= {r[0] for r in db.execute('SELECT fy FROM perf_cache') if r[0]}
    return sorted(fys)


def _figures(rolled):
    """The figures every report shares. policy 3.3 returns both, always: a score
    over what was submitted, and the submission rate over what was expected."""
    return {'score_pct': rolled.score_pct, 'rag': rolled.rag, 'scored': rolled.scored,
            'missing': rolled.missing, 'pending': rolled.pending,
            'expected': rolled.expected, 'submission_pct': rolled.submission_pct,
            'compliant': rolled.compliant, 'non_compliant': rolled.non_compliant}


def _grouped(rows, key):
    """{group name: figures} for a field already on the rows."""
    return {k[0]: _figures(v) for k, v in aggs.aggregate(rows, (key,)).items()
            if k[0] is not None}


def _emp_attr(db, sql):
    """emp_id -> the first (primary) name its master link gives."""
    out = {}
    for emp_id, name, *rest in db.execute(sql):
        out.setdefault(emp_id, (name, rest[0] if rest else None))
    return out


_LOC_SQL = ("SELECT el.emp_id, l.name FROM emp_locations el "
            "JOIN locations l ON l.id = el.loc_id "
            "ORDER BY el.is_primary DESC, l.code")
_SECTOR_SQL = ("SELECT es.emp_id, s.name, s.color FROM emp_sectors es "
               "JOIN sectors s ON s.id = es.sector_id "
               "ORDER BY es.is_primary DESC, s.sort_order, s.code")


def _tagged(db, rows):
    """Rows carrying each employee's location and sector from the masters, the
    primary link first. One place, so the Locations screen, the Sectors screen,
    the Location Report and the Reports tab all group the same rows the same
    way: each of those screens used to total the cached rows for itself."""
    loc, sec = _emp_attr(db, _LOC_SQL), _emp_attr(db, _SECTOR_SQL)
    out = []
    for r in rows:
        name, colour = sec.get(r.get('emp_id'), ('Unassigned', None))
        out.append(dict(r, location=loc.get(r.get('emp_id'), ('Unassigned',))[0],
                        sector=name, sector_color=colour or '#475569'))
    return out


PHDR = ['FY','BS_Month','Emp_Code','MP_Ref','CP_Ref','Metric',
        'Total','Compliant','Non_Compliant','Pct_Compliant','Pct_NC',
        'Target_Val','Actual_Val','Unit','Status','Notes']




@app.route('/api/analytics/summary')
def analytics_summary():
    """Figures for the Reports screen, grouped five ways. Phase 2b: one policy
    figure per group, replacing five SUM(compliant)/SUM(total) queries (D10)."""
    db = get_db()
    flist = [x.strip() for x in request.args.get('fys', '').split(',') if x.strip()]
    rows = _tagged(db, _scored_rows(db, flist or _all_fys(db)))

    def grouped(*keys):
        out = {}
        for key, rolled in aggs.aggregate(rows, keys).items():
            if any(k in (None, '') for k in key):
                continue
            node = out
            for part in key[:-1]:
                node = node.setdefault(part, {})
            node[key[-1]] = _figures(rolled)
        return out

    # by_emp_mp is what one person's own MP tree reads: an employee's profile
    # used to show the whole department's figure for an MP they happen to own.
    return jsonify({'by_fy': grouped('fy'), 'by_month': grouped('fy', 'bs_month'),
                    'by_mp': grouped('fy', 'mp_ref'), 'by_cp': grouped('fy', 'cp_ref'),
                    'by_emp': grouped('fy', 'emp_code'),
                    'by_emp_mp': grouped('fy', 'emp_code', 'mp_ref'),
                    'by_loc': grouped('fy', 'location'),
                    'by_sector': grouped('fy', 'sector'),
                    'months': cal.BS_MONTHS})


@app.route('/api/calendar')
def calendar_api():
    return jsonify({'bs_months': BS_MONTHS, 'quarter_map': BS_Q})

@app.route('/')
def index():
    with open(os.path.join(os.path.dirname(__file__), 'index.html'), 'r', encoding='utf-8') as f:
        html = f.read()
    meta = f'<meta name="csrf-token" content="{session.get("csrf", "")}">'
    return html.replace('<head>', '<head>\n' + meta, 1)


@app.route('/docs/errors.md')
def errors_doc():
    path = os.path.join(os.path.dirname(__file__), 'docs', 'errors.md')
    if not os.path.exists(path):
        raise ApiError('not_found', 'docs/errors.md not found')
    return send_file(path, mimetype='text/markdown')

# ── SAMPLE FILE DOWNLOADS ──────────────────────────────────────────────────
@app.route('/api/samples/<fname>')
def sample_file(fname):
    safe = {'employees':'Sample_Employees.xlsx',
            'mps':'Sample_ManagingPoints.xlsx',
            'cps':'Sample_CheckingPoints.xlsx',
            'perf':'Sample_Performance.csv'}
    if fname not in safe: return 'Not found', 404
    path = os.path.join(os.path.dirname(__file__), safe[fname])
    if not os.path.exists(path): return 'File not found', 404
    return send_file(path, as_attachment=True, download_name=safe[fname])



# ── CASCADE LINKS (frontend-compatible URLs) ──────────────────────────────
# Frontend calls /api/cascade  (not /api/cascade_links)

@app.route('/api/cascade', methods=['GET', 'POST'])
def cascade_api():
    db = get_db()
    if request.method == 'GET':
        rows = db.execute("""
            SELECT cl.*,
              se.name  as sup_name,  se.emp_code as sup_code,
              sub.name as sub_name, sub.emp_code as sub_code,
              cp.ref   as cp_ref,   cp.title     as cp_title,
              mp.ref   as mp_ref,   mp.title     as mp_title
            FROM cascade_links cl
            LEFT JOIN employees se   ON cl.superior_emp_id    = se.id
            LEFT JOIN employees sub  ON cl.subordinate_emp_id = sub.id
            LEFT JOIN cps       cp   ON cl.superior_cp_id     = cp.id
            LEFT JOIN mps       mp   ON cl.subordinate_mp_id  = mp.id
            ORDER BY se.name
        """).fetchall()
        return jsonify(R(rows))

    d = request.json or {}
    # Support both field naming conventions from frontend
    sup_emp  = d.get('superior_emp_id') or d.get('sup_emp_id') or d.get('parent_emp_id')
    sup_cp   = d.get('superior_cp_id')  or d.get('sup_cp_id')  or d.get('cp_id')
    sub_emp  = d.get('subordinate_emp_id') or d.get('sub_emp_id') or d.get('child_emp_id')
    sub_mp   = d.get('subordinate_mp_id') or d.get('sub_mp_id') or d.get('mp_id') or ''

    if not sup_emp or not sup_cp or not sub_emp:
        return jsonify({'error': 'Missing required fields: superior_emp_id, superior_cp_id, subordinate_emp_id'}), 400

    # Duplicate check
    existing = db.execute(
        'SELECT id FROM cascade_links WHERE superior_cp_id=? AND subordinate_emp_id=?',
        (sup_cp, sub_emp)
    ).fetchone()
    if existing:
        return jsonify({'error': 'Link already exists', 'id': existing['id']}), 409

    auto_created = 0
    sub_mp = sub_mp.strip()
    if not sub_mp:
        cp = db.execute('SELECT * FROM cps WHERE id=?', (sup_cp,)).fetchone()
        if not cp:
            # Try by ref
            cp = db.execute('SELECT * FROM cps WHERE ref=?', (sup_cp,)).fetchone()
        if cp:
            new_ref   = f"AUTO-{cp['ref']}"
            new_title = f"[Auto] {(cp['title'] or cp['ref'] or 'Untitled')}"
            ex_mp = db.execute('SELECT id FROM mps WHERE ref=?', (new_ref,)).fetchone()
            if ex_mp:
                sub_mp = ex_mp['id']
            else:
                sub_mp = uid()
                db.execute('INSERT INTO mps(id,ref,title,target,freq,kpi_c,kpi_nc,kpi_total) VALUES(?,?,?,?,?,?,?,?)',
                           (sub_mp, new_ref, new_title, (cp['target'] or ''), (cp['freq'] or 'Monthly'), 0, 0, 0))
                db.execute('INSERT OR IGNORE INTO mp_owners(mp_id,emp_id) VALUES(?,?)', (sub_mp, sub_emp))
            auto_created = 1

    link_id = uid()
    db.execute('INSERT INTO cascade_links(id,superior_emp_id,superior_cp_id,subordinate_emp_id,subordinate_mp_id,auto_created,created_at) VALUES(?,?,?,?,?,?,?)',
               (link_id, sup_emp, sup_cp, sub_emp, sub_mp, auto_created,
                datetime.datetime.now().isoformat()))
    db.commit()
    return jsonify({
        'id': link_id, 'subordinate_mp_id': sub_mp,
        'auto_created': bool(auto_created), 'ok': True
    })


@app.route('/api/cascade/<lid>', methods=['DELETE'])
def cascade_del(lid):
    db = get_db()
    row = db.execute('SELECT * FROM cascade_links WHERE id=?', (lid,)).fetchone()
    if not row: return jsonify({'error': 'Not found'}), 404
    if row['auto_created']:
        db.execute('DELETE FROM mps WHERE id=?', (row['subordinate_mp_id'],))
        db.execute('DELETE FROM mp_owners WHERE mp_id=?', (row['subordinate_mp_id'],))
    db.execute('DELETE FROM cascade_links WHERE id=?', (lid,))
    db.commit()
    return jsonify({'ok': True})


@app.route('/api/cascade/tree')
def cascade_tree():
    db  = get_db()
    eid = request.args.get('emp_id')

    # Build tree: emp → roles → mps → cps → cascade children
    emp_q = "SELECT * FROM employees" + (" WHERE id=?" if eid else "") + " ORDER BY level, name"
    emps  = R(db.execute(emp_q, (eid,) if eid else ()).fetchall())

    links = R(db.execute("""
        SELECT cl.*,
          se.name as sup_name, sub.name as sub_name,
          cp.ref as cp_ref, cp.title as cp_title,
          mp.ref as mp_ref
        FROM cascade_links cl
        LEFT JOIN employees se  ON cl.superior_emp_id    = se.id
        LEFT JOIN employees sub ON cl.subordinate_emp_id = sub.id
        LEFT JOIN cps cp        ON cl.superior_cp_id     = cp.id
        LEFT JOIN mps mp        ON cl.subordinate_mp_id  = mp.id
    """).fetchall())

    # Index links by superior_cp_id for fast lookup
    by_cp = {}
    for lnk in links:
        key = lnk['superior_cp_id']
        by_cp.setdefault(key, []).append(lnk)

    tree = []
    for emp in emps:
        eid_  = emp['id']
        roles = R(db.execute("""
            SELECT r.* FROM roles r
            JOIN emp_roles er ON r.id = er.role_id
            WHERE er.emp_id=?
        """, (eid_,)).fetchall())

        role_nodes = []
        for role in roles:
            mps_ = R(db.execute("""
                SELECT m.* FROM mps m
                JOIN role_mps rm ON m.id = rm.mp_id
                WHERE rm.role_id=?
            """, (role['id'],)).fetchall())

            mp_nodes = []
            for mp in mps_:
                cps_ = R(db.execute("""
                    SELECT c.* FROM cps c WHERE c.mp_id=?
                """, (mp['id'],)).fetchall())

                cp_nodes = []
                for cp in cps_:
                    children = by_cp.get(cp['id'], [])
                    cp_nodes.append({**cp, 'cascade_children': children})

                mp_nodes.append({**mp, 'cps': cp_nodes})
            role_nodes.append({**role, 'mps': mp_nodes})

        tree.append({**emp, 'roles': role_nodes})

    return jsonify({'tree': tree, 'links': links})


@app.route('/api/org/cascade_assign', methods=['POST'])
def cascade_assign():
    """Alternative cascade creation endpoint used by org chart view"""
    d       = request.json or {}
    sup_emp = d.get('parent_emp_id') or d.get('superior_emp_id')
    cp_id   = d.get('cp_id') or d.get('superior_cp_id')
    sub_emp = d.get('child_emp_id') or d.get('subordinate_emp_id')
    sub_mp  = (d.get('mp_id') or d.get('subordinate_mp_id') or '').strip()

    if not sup_emp or not cp_id or not sub_emp:
        return jsonify({'error': 'Missing fields: superior_emp_id, superior_cp_id, subordinate_emp_id'}), 400

    db = get_db()

    # Duplicate check
    existing = db.execute(
        'SELECT id FROM cascade_links WHERE superior_cp_id=? AND subordinate_emp_id=?',
        (cp_id, sub_emp)
    ).fetchone()
    if existing:
        return jsonify({'ok': True, 'id': existing['id'], 'existing': True})

    auto_created = 0
    if not sub_mp:
        cp = db.execute('SELECT * FROM cps WHERE id=?', (cp_id,)).fetchone()
        if not cp:
            cp = db.execute('SELECT * FROM cps WHERE ref=?', (cp_id,)).fetchone()
        if cp:
            new_ref   = f"AUTO-{cp['ref'] or uid()}"
            new_title = f"[Auto] {(cp['title'] or cp['ref'] or 'Untitled')}"
            ex_mp = db.execute('SELECT id FROM mps WHERE ref=?', (new_ref,)).fetchone()
            if ex_mp:
                sub_mp = ex_mp['id']
            else:
                sub_mp = uid()
                db.execute('INSERT INTO mps(id,ref,title,target,freq,kpi_c,kpi_nc,kpi_total) VALUES(?,?,?,?,?,?,?,?)',
                           (sub_mp, new_ref, new_title,
                            (cp['target'] or ''), (cp['freq'] or 'Monthly'), 0, 0, 0))
                db.execute('INSERT OR IGNORE INTO mp_owners(mp_id,emp_id) VALUES(?,?)', (sub_mp, sub_emp))
            auto_created = 1

    lid = uid()
    db.execute('INSERT INTO cascade_links(id,superior_emp_id,superior_cp_id,subordinate_emp_id,subordinate_mp_id,auto_created,created_at) VALUES(?,?,?,?,?,?,?)',
               (lid, sup_emp, cp_id, sub_emp, sub_mp, auto_created,
                datetime.datetime.now().isoformat()))
    db.commit()
    return jsonify({'ok': True, 'id': lid, 'auto_created': bool(auto_created)})


@app.route('/api/bs_today')
def bs_today():
    dt  = datetime.datetime.now()
    fy, bsm = ad_date_to_fy_and_month(dt)
    return jsonify({'date': dt.strftime('%Y-%m-%d'), 'fy': fy,
                    'bs_month': bsm, 'quarter': bs_q(bsm)})

# ── SECTORS (stub — keeps frontend from 404-ing) ──────────────────────────
@app.route('/api/sectors', methods=['GET','POST'])
def sectors_api():
    db = get_db()  # table created by migration 0001
    if request.method == 'GET':
        rows = db.execute("SELECT * FROM sectors ORDER BY sort_order,name").fetchall()
        return jsonify(R(rows))
    d   = request.json or {}
    sid = d.get('id') or uid()
    db.execute("INSERT OR REPLACE INTO sectors(id,code,name,description,color,sort_order) VALUES(?,?,?,?,?,?)",
               (sid, d.get('code',''), d.get('name',''), d.get('description',''),
                d.get('color','#475569'), d.get('sort_order',0)))
    db.commit()
    return jsonify({'id': sid})

@app.route('/api/sectors/<sid>', methods=['PUT','DELETE'])
def sector_api(sid):
    db = get_db()
    if request.method == 'DELETE':
        db.execute("DELETE FROM sectors WHERE id=?", (sid,)); db.commit()
        return jsonify({'ok': True})
    d = request.json or {}
    db.execute("UPDATE sectors SET code=?,name=?,description=?,color=?,sort_order=? WHERE id=?",
               (d.get('code',''), d.get('name',''), d.get('description',''),
                d.get('color','#475569'), d.get('sort_order',0), sid))
    db.commit()
    return jsonify({'ok': True})

# ── LOCATIONS ─────────────────────────────────────────────────────────────

# ── LOCATIONS ─────────────────────────────────────────────────────────────

@app.route('/api/locations', methods=['GET','POST'])
def locations_api():
    db = get_db()
    # tables created by migration 0001

    if request.method == 'GET':
        locs = R(db.execute("SELECT * FROM locations ORDER BY code").fetchall())
        for loc in locs:
            loc['emp_ids'] = [r['emp_id'] for r in db.execute(
                "SELECT emp_id FROM location_employees WHERE loc_id=?", (loc['id'],))]
        return jsonify(locs)

    d      = request.json or {}
    lid    = d.get('id') or uid()
    code   = d.get('code','').strip()
    name   = d.get('name','').strip()
    if not code or not name:
        return jsonify({'error':'code and name required'}), 400
    log_audit("LOC_SAVE","location",lid,"Saved location "+str(lid))
    db.execute(
        "INSERT OR REPLACE INTO locations(id,code,name,address,type,dept,active) VALUES(?,?,?,?,?,?,?)",
        (lid, code, name, d.get('address',''), d.get('type','Branch'), d.get('dept','Ops'), 1 if d.get('active',True) else 0)
    )
    db.execute("DELETE FROM location_employees WHERE loc_id=?", (lid,))
    for eid in d.get('emp_ids',[]):
        db.execute("INSERT OR IGNORE INTO location_employees(loc_id,emp_id) VALUES(?,?)", (lid, eid))
    # Keep emp_locations in sync (employee-side junction table)
    for eid in d.get('emp_ids',[]):
        db.execute("INSERT OR IGNORE INTO emp_locations(emp_id,loc_id,is_primary) VALUES(?,?,0)", (eid, lid))
    # Remove emp_locations rows for employees no longer assigned
    all_emp_ids_for_loc = set(d.get('emp_ids',[]))
    old_emp_rows = db.execute("SELECT emp_id FROM emp_locations WHERE loc_id=?", (lid,)).fetchall()
    for row in old_emp_rows:
        if row['emp_id'] not in all_emp_ids_for_loc:
            db.execute("DELETE FROM emp_locations WHERE emp_id=? AND loc_id=?", (row['emp_id'], lid))
    db.commit()
    return jsonify({'id': lid})


@app.route('/api/locations/<lid>', methods=['PUT','DELETE'])
def location_api(lid):
    db = get_db()
    if request.method == 'DELETE':
        db.execute("DELETE FROM locations WHERE id=?", (lid,))
        db.execute("DELETE FROM location_employees WHERE loc_id=?", (lid,))
        db.execute("DELETE FROM emp_locations WHERE loc_id=?", (lid,))
        db.commit()
        return jsonify({'ok': True})
    d      = request.json or {}
    code   = d.get('code','').strip()
    name   = d.get('name','').strip()
    if not code or not name:
        return jsonify({'error':'code and name required'}), 400
    db.execute(
        "UPDATE locations SET code=?,name=?,address=?,type=?,dept=?,active=? WHERE id=?",
        (code, name, d.get('address',''), d.get('type','Branch'), d.get('dept','Ops'), 1 if d.get('active',True) else 0, lid)
    )
    db.execute("DELETE FROM location_employees WHERE loc_id=?", (lid,))
    for eid in d.get('emp_ids',[]):
        db.execute("INSERT OR IGNORE INTO location_employees(loc_id,emp_id) VALUES(?,?)", (lid, eid))
    db.commit()
    return jsonify({'ok': True})


# ── BULK DELETES ───────────────────────────────────────────────────────────
@app.route('/api/perf/bulk_delete', methods=['POST'])
def perf_bulk_delete():
    d   = request.json or {}
    fy  = (d.get('fy') or '').strip()
    if not fy: return json_error('FY required')
    db   = get_db()
    subs.assert_writable(db, fy, current_user())
    q2   = "SELECT * FROM main.perf WHERE fy=?"; args = [fy]
    if d.get('month'):    q2 += " AND bs_month=?";  args.append(d['month'])
    if d.get('emp_code'): q2 += " AND emp_code=?";  args.append(d['emp_code'])
    if d.get('mp_ref'):   q2 += " AND mp_ref=?";    args.append(d['mp_ref'])
    if d.get('cp_ref'):   q2 += " AND cp_ref=?";    args.append(d['cp_ref'])
    rows = db.execute(q2, args).fetchall()
    if d.get('preview'): return jsonify({'count': len(rows)})
    _refuse_dataset_rows(db, rows)
    with atomic_with_master(db):
        subs.assert_writable(db, fy, current_user())
        for r in rows:
            db.execute("DELETE FROM main.perf WHERE id=?", (r['id'],))
        subs.update_cache(db, fy)
        log_audit('PERF_BULK_DELETE', 'perf', fy, f'Deleted {len(rows)} rows in FY {fy}', conn=db,
                  dept_code=g.dept_code, old=[dict(r) for r in rows], reason=d.get('reason', ''))
    return jsonify({'deleted': len(rows)})

@app.route('/api/perf/bulk_delete_fy', methods=['POST'])
def perf_bulk_delete_fy():
    d  = request.json or {}
    fy = (d.get('fy') or '').strip()
    if not fy: return json_error('FY required')
    return jsonify(_whole_fy_delete(fy, drop_cache_row=False))

@app.route('/api/employees/bulk_delete', methods=['POST'])
def employees_bulk_delete():
    ids = (request.json or {}).get('ids', [])
    if not ids: return jsonify({'deleted': 0})
    done = soft_delete(get_db(), 'employee', ids)
    return jsonify({'deleted': len(done), 'soft_deleted': True})

@app.route('/api/mps/bulk_delete', methods=['POST'])
def mps_bulk_delete():
    ids = (request.json or {}).get('ids', [])
    done = soft_delete(get_db(), 'mp', ids)
    return jsonify({'deleted': len(done), 'soft_deleted': True})

@app.route('/api/cps/bulk_delete', methods=['POST'])
def cps_bulk_delete():
    ids = (request.json or {}).get('ids', [])
    done = soft_delete(get_db(), 'cp', ids)
    return jsonify({'deleted': len(done), 'soft_deleted': True})

# ── SIMPLE PERF IMPORT TEMPLATE ────────────────────────────────────────────

@app.route('/api/perf/import_simple', methods=['POST'])
def import_perf_simple():
    """Replace per row, as today, for importers holding perf.edit. For others a
    row whose key exists is rejected and reported; new keys are added. One
    transaction per file (DM-1a): two rows for the same month still behave as
    today (last wins for perf.edit holders, second rejected for others), each
    replace is audited as PERF_REPLACE in the same transaction, and an unexpected
    error writes nothing."""
    f = request.files.get('file')
    if not f: return json_error('No file')
    ext  = f.filename.lower().split('.')[-1]
    db   = get_db()
    u = current_user()
    can_replace = perm.has('perf.edit', u)
    rows = []
    if ext in ('xlsx','xls'):
        if not HAS_OPENPYXL: return json_error('pip install openpyxl')
        wb = openpyxl.load_workbook(f, data_only=True); ws = wb.active
        hdrs = [str(c.value or '').strip().lower() for c in next(ws.iter_rows(min_row=1,max_row=1))]
        for row in ws.iter_rows(min_row=2, values_only=True):
            rows.append({h: str(v if v is not None else '').strip() for h,v in zip(hdrs, row)})
    else:
        text = f.read().decode('utf-8-sig')
        rows = list(csv.DictReader(io.StringIO(text)))
    total_rows = len(rows)
    _row_cap(total_rows)
    outcomes, fys = [], set()
    with atomic_with_master(db):
        for i, row in enumerate(rows, 2):
            row = {str(k).lower().strip(): v for k, v in row.items() if k is not None}
            date_str = (row.get('date') or '').strip()
            ec  = (row.get('emp_code') or '').strip()
            cpr = (row.get('cp_ref')   or '').strip()
            if not date_str or not ec or not cpr: continue
            if date_str.lower().startswith('yyyy') or ec.lower().startswith('employee'): continue
            key = f'{ec}/{cpr}/{date_str}'
            try:
                total = int(_num(row.get('total'), 0)); compliant = int(_num(row.get('compliant'), 0))
                if compliant > total:
                    raise ApiError('bad_request', f'Compliant ({compliant}) cannot exceed total ({total})')
                w = subs.check_write(db, u, emp_code=ec, cp_ref=cpr, date=date_str, total=total,
                                     compliant=compliant, actual_val=_num(row.get('actual_val'), None),
                                     mode='replace' if can_replace else 'skip', source='import')
                res, old = subs._upsert_perf(db, w, (row.get('notes') or '').strip())
                if can_replace:
                    fys.add(w['fy'])
                    log_audit('PERF_REPLACE', 'perf', res['id'], f"Correction for {w['cp']['ref']} {w['pkey']}",
                              conn=db, old=old, new=res, reason='import_simple')
                    _row_outcome(outcomes, i, key, 'replaced' if res.get('replaced') else 'added')
                elif res.get('skipped'):
                    _row_outcome(outcomes, i, key, 'rejected', 'a result already exists for this month; '
                                 'only perf.edit holders can replace it')
                else:
                    fys.add(w['fy'])
                    _row_outcome(outcomes, i, key, 'added')
            except ApiError as e:
                _row_outcome(outcomes, i, key, 'rejected', e.detail)
        for fy_ in sorted(fys):
            subs.update_cache(db, fy_)
        out = _import_summary(outcomes, {'total_rows': total_rows})
        log_audit('PERF_IMPORT', 'perf', 'batch', f"import_simple: {out['added']} added, {out['replaced']} replaced, "
                  f"{out['rejected']} rejected", conn=db, dept_code=g.dept_code)
    return jsonify(out)

# ── PERF EXCEPTIONS ────────────────────────────────────────────────────────

@app.route('/api/org/tree')
def org_tree():
    """The manager tree with each person's figure and their subtree's.

    Phase 2b: both come from the scoring service. The rollup used to add record
    counts up the tree, so a manager inherited the volume of everyone beneath them
    and a single busy CP decided the branch (D10). A subtree figure is now the
    equal mean of every cell it contains (policy 3.7), which is what "the level
    below" means once people, not records, are being compared.
    """
    db = get_db()
    fy = request.args.get('fy', '2081-82')
    emps = R(db.execute("SELECT * FROM employees ORDER BY level,name").fetchall())
    by_emp = collections.defaultdict(list)
    for r in _scored_rows(db, [fy]):
        by_emp[r.get('emp_id')].append(r)

    def build(eid):
        emp = next((e for e in emps if e['id'] == eid), None)
        if not emp:
            return None, []
        children, subtree = [], list(by_emp.get(eid, []))
        for child in [e for e in emps if e.get('manager_id') == eid]:
            node, rows = build(child['id'])
            if node:
                children.append(node)
                subtree += rows
        mps_ = R(db.execute("SELECT m.* FROM mps m JOIN mp_owners o ON m.id=o.mp_id "
                            "WHERE o.emp_id=?", (eid,)).fetchall())
        for mp in mps_:
            mp['cps'] = R(db.execute("SELECT * FROM cps WHERE mp_id=?", (mp['id'],)).fetchall())
        roles_ = R(db.execute("SELECT r.* FROM roles r JOIN emp_roles er ON r.id=er.role_id "
                              "WHERE er.emp_id=?", (eid,)).fetchall())
        return {**emp,
                'own': _figures(aggs.rolled(by_emp.get(eid, []))),
                'rollup': _figures(aggs.rolled(subtree)),
                'children': children, 'mps': mps_, 'roles': roles_, 'locations': []}, subtree

    roots = [e for e in emps if not e.get('manager_id')
             or not any(x['id'] == e['manager_id'] for x in emps)]
    return jsonify([node for node, _rows in (build(r['id']) for r in roots) if node])


@app.route('/api/org/move', methods=['POST'])
def org_move():
    d   = request.json or {}
    eid = d.get('emp_id'); mgr = d.get('new_manager_id')
    if not eid: return json_error('emp_id required')
    db  = get_db()
    db.execute("UPDATE employees SET manager_id=? WHERE id=?", (mgr or None, eid))
    db.commit(); return jsonify({'ok': True})

@app.route('/api/org/assign_mp', methods=['POST'])
def org_assign_mp():
    d  = request.json or {}
    db = get_db()
    db.execute("INSERT OR IGNORE INTO emp_mps(emp_id,mp_id) VALUES(?,?)", (d.get('emp_id',''), d.get('mp_id','')))
    db.execute("INSERT OR IGNORE INTO mp_owners(mp_id,emp_id) VALUES(?,?)", (d.get('mp_id',''), d.get('emp_id','')))
    db.commit(); return jsonify({'ok': True})

@app.route('/api/org/assign_cp', methods=['POST'])
def org_assign_cp():
    d  = request.json or {}
    db = get_db()
    db.execute("INSERT OR IGNORE INTO emp_cps(emp_id,cp_id) VALUES(?,?)", (d.get('emp_id',''), d.get('cp_id','')))
    db.execute("INSERT OR IGNORE INTO cp_owners(cp_id,emp_id) VALUES(?,?)", (d.get('cp_id',''), d.get('emp_id','')))
    db.commit(); return jsonify({'ok': True})

# ── ANALYTICS WIDGET ───────────────────────────────────────────────────────
@app.route('/api/analytics/widget')
def analytics_widget():
    """Dashboard widget figures. Phase 2b: the policy score replaces the four
    volume sums this endpoint used to do by hand, one per metric (D10)."""
    db = get_db()
    fy = request.args.get('fy', '2081-82')
    metric = request.args.get('metric', 'overall')
    emp_id = request.args.get('emp_id', '')
    mp_ref = request.args.get('mp_ref', '')
    rows = _scored_rows(db, [fy], emp_ids=[emp_id] if emp_id else None)
    if mp_ref:
        rows = [r for r in rows if r.get('mp_ref') == mp_ref]
    summary = _figures(aggs.rolled(rows))

    group = {'by_month': 'bs_month', 'by_mp': 'mp_ref', 'by_emp': 'emp_code'}.get(metric)
    if not group:
        return jsonify({'summary': summary, 'labels': ['Compliant', 'NC'],
                        'values': [summary['compliant'], summary['non_compliant']]})
    figures = _grouped(rows, group)
    order = cal.BS_MONTHS if group == 'bs_month' else sorted(figures)
    labels, values = [], []
    for name in order:
        fig = figures.get(name)
        if not fig or fig['score_pct'] is None:
            continue
        labels.append(name[:3] if group == 'bs_month' else name)
        values.append(fig['score_pct'])
    return jsonify({'summary': summary, 'labels': labels, 'values': values})


@app.route('/api/analytics/employee_trend/<emp_code>')
def employee_trend(emp_code):
    """One employee's month-by-month figure. Phase 2b: the policy score, and the
    months BS order comes from calendar_service rather than a local copy."""
    db = get_db()
    fy = request.args.get('fy', '')
    emp = db.execute('SELECT id FROM employees WHERE emp_code=?', (emp_code,)).fetchone()
    fys = [fy] if fy else [r[0] for r in db.execute(
        'SELECT DISTINCT fy FROM perf WHERE emp_code=? ORDER BY fy', (emp_code,))]
    rows = _scored_rows(db, fys, emp_ids=[emp['id']] if emp else None) if fys else []
    result = {}
    for key, rolled in aggs.aggregate(rows, ('fy', 'bs_month')).items():
        year, month = key
        if not year or not month:
            continue
        result.setdefault(year, {m: None for m in cal.BS_MONTHS})[month] = _figures(rolled)
    return jsonify({'months': cal.BS_MONTHS, 'data': result})


@app.route('/api/analytics/by_location')
def analytics_by_location():
    """Results grouped by each employee's location from the Locations master
    (primary link first). OD-DM16 fixed the query, which read a p.loc column perf
    does not have and swallowed the error, so this view was always empty (D19).
    Phase 2b replaces the status-share percentage with the policy figure."""
    db = get_db()
    fy = request.args.get('fy', '')
    rows = _tagged(db, _scored_rows(db, [fy] if fy else _all_fys(db)))
    return jsonify(_grouped(rows, 'location'))


@app.route('/api/analytics/by_sector')
def analytics_by_sector():
    """Results grouped by each employee's sector from the Sectors master (primary
    link first). OD-DM16 stopped it grouping by the free-text employees.dept;
    Phase 2b replaces the status-share percentage with the policy figure."""
    db = get_db()
    fy = request.args.get('fy', '')
    rows = _tagged(db, _scored_rows(db, [fy] if fy else _all_fys(db)))
    out = _grouped(rows, 'sector')
    for name, fig in out.items():
        mine = [r for r in rows if r.get('sector') == name]
        fig.update(name=name, color=mine[0]['sector_color'],
                   emp_count=len({r.get('emp_id') for r in mine}))
    return jsonify(out)


# ── DASHBOARD LAYOUTS ──────────────────────────────────────────────────────
@app.route('/api/dashboard_layouts', methods=['GET','POST'])
def dashboard_layouts():
    """Layouts are keyed by the signed-in user (1.6), never by a client-sent name."""
    db = get_db()
    me = (current_user() or {}).get('username', '')
    if request.method == 'GET':
        rows = R(db.execute("SELECT * FROM dashboard_layouts WHERE user=? ORDER BY created_at", (me,)).fetchall())
        for r in rows:
            try: r['layout'] = json.loads(r.get('layout_json') or '[]')
            except ValueError: r['layout'] = []
        return jsonify(rows)
    d   = request.json or {}
    lid = d.get('id') or uid()
    now = datetime.datetime.now().isoformat()
    owner = db.execute("SELECT user FROM dashboard_layouts WHERE id=?", (lid,)).fetchone()
    if owner and owner['user'] != me:
        raise ApiError('forbidden_capability', 'This layout belongs to another user')
    layout_data = json.dumps(d.get('layout', []))
    if owner:
        db.execute("UPDATE dashboard_layouts SET name=?, layout_json=?, updated_at=? WHERE id=?",
                   (d.get('name','Layout'), layout_data, now, lid))
    else:
        db.execute("INSERT INTO dashboard_layouts(id,name,user,layout_json,created_at,updated_at) VALUES(?,?,?,?,?,?)",
                   (lid, d.get('name','Layout'), me, layout_data, now, now))
    db.commit()
    return jsonify({'id': lid})

@app.route('/api/dashboard_layouts/<lid>', methods=['DELETE'])
def delete_dashboard_layout(lid):
    db = get_db()
    db.execute("DELETE FROM dashboard_layouts WHERE id=? AND user=?", (lid, (current_user() or {}).get('username', '')))
    db.commit()
    return jsonify({'ok': True})


# ══════════════════════════════════════════════════════════
# EXPORT ROUTES
# ══════════════════════════════════════════════════════════

def _xl_sheet(cols, rows_data):
    """Build xlsx bytes with zero dependencies."""
    import io as _io, zipfile as _zf
    def ex(s):
        return str(s or '').replace('&','&amp;').replace('<','&lt;').replace('>','&gt;').replace('"','&quot;')
    ws = '<row r="1">'+''.join(f'<c r="{chr(65+i)}1" t="inlineStr"><is><t>{ex(col)}</t></is></c>' for i,col in enumerate(cols))+'</row>'
    for ri,row in enumerate(rows_data, 2):
        ws += f'<row r="{ri}">'+''.join(f'<c r="{chr(65+i)}{ri}" t="inlineStr"><is><t>{ex(v)}</t></is></c>' for i,v in enumerate(row))+'</row>'
    ws_xml = f'<?xml version="1.0" encoding="UTF-8"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>{ws}</sheetData></worksheet>'
    wb_xml = '<?xml version="1.0" encoding="UTF-8"?><workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="Data" sheetId="1" r:id="rId1"/></sheets></workbook>'
    rels   = '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/></Relationships>'
    ct     = '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/></Types>'
    rels_root = '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>'
    buf = _io.BytesIO()
    with _zf.ZipFile(buf,'w',_zf.ZIP_DEFLATED) as z:
        z.writestr('[Content_Types].xml', ct)
        z.writestr('_rels/.rels', rels_root)
        z.writestr('xl/_rels/workbook.xml.rels', rels)
        z.writestr('xl/workbook.xml', wb_xml)
        z.writestr('xl/worksheets/sheet1.xml', ws_xml)
    buf.seek(0); return buf.read()

def _xl_response(data, filename):
    return data, 200, {
        'Content-Type': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        'Content-Disposition': f'attachment; filename="{filename}"'}

#: the one place a RAG band becomes a colour on the server. The bands are
#: scoring_service's (policy 3.6) — only the print page's palette lives here.
_RAG_HEX = {'green': '#16a34a', 'amber': '#d97706', 'red': '#dc2626', 'grey': '#6b7a99'}


def _html_page(title, body, subtitle=''):
    return f"""<!DOCTYPE html><html><head><meta charset="UTF-8"><style>
body{{font-family:Arial,sans-serif;margin:0;padding:24px;color:#0f1a2e;font-size:12px}}
h1{{font-size:16px;font-weight:700;color:#0a1628;margin:0 0 2px}}
.sub{{font-size:11px;color:#6b7a99;margin-bottom:16px}}
table{{width:100%;border-collapse:collapse;margin-bottom:24px}}
thead th{{background:#0a1628;color:#fff;padding:7px 10px;text-align:left;font-size:11px;font-weight:700}}
tbody tr:nth-child(even){{background:#f7f8fb}}
td{{padding:6px 10px;border-bottom:1px solid #e8eaf0;font-size:11px;vertical-align:top}}
.ref{{font-family:monospace;color:#1d4ed8;font-weight:700}}
.badge{{display:inline-block;padding:1px 6px;border-radius:4px;font-size:10px;font-weight:700}}
.l1{{background:#e0e7ff;color:#3730a3}}.l2{{background:#dcfce7;color:#166534}}.l3{{background:#fef9c3;color:#854d0e}}
.role-row{{background:#eef2ff!important;font-weight:700}}
.mp-row{{background:#f0fdf4!important}}
.no-print{{margin-bottom:12px}}
@media print{{.no-print{{display:none}}@page{{margin:12mm}}.page-break{{page-break-before:always}}}}
.tab-bar{{display:flex;gap:4px;margin-bottom:20px;border-bottom:2px solid #EEEEEE;padding-bottom:0}}
.tab-btn{{font-family:'Montserrat',sans-serif;font-size:11px;font-weight:700;padding:8px 18px;border:none;background:none;cursor:pointer;color:#777;border-bottom:3px solid transparent;margin-bottom:-2px;text-transform:uppercase;letter-spacing:.3px}}
.tab-btn.active{{color:#ED1C24;border-bottom-color:#ED1C24}}
.tab-btn:hover{{color:#ED1C24}}
.tab-panel{{display:none}}.tab-panel.active{{display:block}}
.audit-table td{{font-size:11px;padding:8px 12px}}
.audit-action{{font-family:'Montserrat',sans-serif;font-weight:700;font-size:10px;padding:2px 7px;border-radius:3px;background:#F0FDF4;color:#166634}}
.audit-action.login{{background:#EFF6FF;color:#1D4ED8}}
.audit-action.delete,.audit-action.disable{{background:#FFF0F0;color:#ED1C24}}
.audit-action.edit{{background:#FFFBEB;color:#92400E}}
</style></head><body>
<div class="no-print"><button onclick="window.print()" style="padding:6px 16px;background:#1d4ed8;color:#fff;border:none;border-radius:6px;cursor:pointer;margin-right:8px">🖨 Print / Save PDF</button><button onclick="window.close()" style="padding:6px 16px;background:#f1f5f9;color:#0f1a2e;border:1px solid #e2e8f0;border-radius:6px;cursor:pointer">Close</button></div>
<h1>{title}</h1><div class="sub">{subtitle}</div>
{body}
</body></html>"""

# ── ORG TREE HTML/PDF ──────────────────────────────────────────────────────
@app.route('/api/export/org_tree_html')
def export_org_tree_html():
    from datetime import datetime as _dt
    fy  = request.args.get('fy','')
    loc = request.args.get('loc','')
    db  = get_db()

    emps = {e['id']: dict(e) for e in db.execute("SELECT * FROM employees ORDER BY level,name")}
    mps_map = {}
    for row in db.execute("SELECT mp_id,emp_id FROM mp_owners"):
        mps_map.setdefault(row['emp_id'],[]).append(row['mp_id'])
    cps_map = {}
    for row in db.execute("SELECT cp_id,emp_id FROM cp_owners"):
        cps_map.setdefault(row['emp_id'],[]).append(row['cp_id'])

    # Compliance by employee: the policy figure (Phase 2b), not the status share
    _rows = _scored_rows(db, [fy] if fy else _all_fys(db))
    perf_by_code = {code: _figures(rolled) for (code,), rolled
                    in aggs.aggregate(_rows, ('emp_code',)).items() if code}

    rows = []
    for lvl in [1,2,3]:
        for e in [v for v in emps.values() if v.get('level')==lvl]:
            pr = perf_by_code.get(e.get('emp_code', ''), {})
            pct = f"{pr['score_pct']}%" if pr.get('score_pct') is not None else "—"
            submitted = (f"{pr['scored']}/{pr['expected']}" if pr.get('expected') else "—")
            mgr = emps.get(e.get('manager_id',''),{}).get('name','—')
            rows.append([
                f"L{lvl}", e.get('emp_code',''), e.get('name',''), e.get('role','') or e.get('dept',''),
                mgr, len(mps_map.get(e['id'],[])), len(cps_map.get(e['id'],[])),
                submitted, pct, pr.get('rag', 'grey')
            ])

    cols = ['Level','Emp Code','Name','Role/Dept','Manager','MPs','CPs','Submitted','Score%']
    thead = ''.join(f'<th>{h}</th>' for h in cols)
    tbody = ''
    cur_lvl = None
    for row in rows:
        if row[0] != cur_lvl:
            cur_lvl = row[0]
            lbl = {'L1':'Head of Department','L2':'Team Lead / Manager','L3':'Operations Staff'}.get(cur_lvl,'')
            tbody += f'<tr class="role-row"><td colspan="9" style="padding:10px;font-size:12px;color:#1e40af">▸ {cur_lvl} — {lbl}</td></tr>'
        score = row[8]
        color = _RAG_HEX[row[9]]
        tbody += f'<tr><td>{row[0]}</td><td class="ref">{row[1]}</td><td><b>{row[2]}</b></td><td style="color:#475569">{row[3]}</td><td style="color:#6b7a99">{row[4]}</td><td style="text-align:center">{row[5]}</td><td style="text-align:center">{row[6]}</td><td style="text-align:center">{row[7]}</td><td style="font-weight:700;color:{color}">{score}</td></tr>'

    body = f'<table><thead><tr>{thead}</tr></thead><tbody>{tbody}</tbody></table>'
    fy_label = f"FY {fy}" if fy else "All FY"
    subtitle = f"{fy_label} · {loc or 'All Locations'} · Generated {_dt.now().strftime('%Y-%m-%d %H:%M')}"
    return _html_page("Organisation Tree — Compliance Summary", body, subtitle), 200, {'Content-Type':'text/html;charset=utf-8'}


# ── SINGLE EMPLOYEE MPCP EXCEL ─────────────────────────────────────────────
@app.route('/api/export/employee_mpcp_excel/<eid>')
def export_employee_mpcp_excel(eid):
    from datetime import datetime as _dt
    db  = get_db()
    emp = db.execute("SELECT * FROM employees WHERE id=?", (eid,)).fetchone()
    if not emp: return jsonify({'error':'Not found'}), 404
    emp = dict(emp)
    mps = db.execute("SELECT m.* FROM mps m JOIN mp_owners o ON o.mp_id=m.id WHERE o.emp_id=? ORDER BY m.ref", (eid,)).fetchall()
    cols = ['Role/Objective','S.N.','Managing Point','UoM','MP-Ref','Target','Freq','CP S.N.','Checking Point','CP-Ref','CP Target','CP Freq']
    rows = []
    for mp in mps:
        mp = dict(mp)
        cps = db.execute("SELECT * FROM cps WHERE mp_id=? ORDER BY ref", (mp['id'],)).fetchall()
        if not cps:
            rows.append([emp.get('role',''), mp['ref'], mp['title'], '', mp['ref'], mp.get('target',''), mp.get('freq',''), '', '', '', '', ''])
        for j,cp in enumerate(cps):
            cp = dict(cp)
            rows.append([
                emp.get('role','') if j==0 else '',
                mp['ref'] if j==0 else '',
                mp['title'] if j==0 else '',
                '', mp['ref'] if j==0 else '',
                mp.get('target','') if j==0 else '',
                mp.get('freq','') if j==0 else '',
                cp['ref'], cp['title'], cp['ref'],
                cp.get('target',''), cp.get('freq','')
            ])
    data = _xl_sheet(cols, rows)
    fname = f"MPCP_{emp.get('emp_code','EMP')}_{emp['name'].replace(' ','_')}_{_dt.now().strftime('%Y%m%d')}.xlsx"
    return _xl_response(data, fname)


# ── FULL TEAM MPCP BOOK (Excel — one row per CP, hierarchical) ─────────────
@app.route('/api/export/team_mpcp_excel')
def export_team_mpcp_excel():
    from datetime import datetime as _dt
    fy  = request.args.get('fy','')
    db  = get_db()
    emps = db.execute("SELECT * FROM employees ORDER BY level,name").fetchall()
    cols = ['Level','Emp Code','Employee','Dept','Role/Obj','MP Ref','Managing Point','MP Target','MP Freq','CP Ref','Checking Point','CP Target','CP Freq','FY','Compliance%']
    team_rows = _scored_rows(db, [fy] if fy else _all_fys(db))
    rows = []
    for emp in emps:
        emp = dict(emp)
        mps = db.execute("SELECT m.* FROM mps m JOIN mp_owners o ON o.mp_id=m.id WHERE o.emp_id=? ORDER BY m.ref",(emp['id'],)).fetchall()
        if not mps:
            rows.append([f"L{emp.get('level',3)}", emp.get('emp_code',''), emp['name'], emp.get('dept',''), emp.get('role',''), '','','','','','','','','',''])
            continue
        for mp in mps:
            mp = dict(mp)
            cps = db.execute("SELECT * FROM cps WHERE mp_id=? ORDER BY ref",(mp['id'],)).fetchall()
            fig = _figures(aggs.rolled(
                [r for r in team_rows if r.get('mp_ref') == mp['ref']
                 and r.get('emp_code') == emp.get('emp_code', '')]))
            pct = f"{fig['score_pct']}%" if fig['score_pct'] is not None else ""
            if not cps:
                rows.append([f"L{emp.get('level',3)}", emp.get('emp_code',''), emp['name'], emp.get('dept',''), emp.get('role',''), mp['ref'], mp['title'], mp.get('target',''), mp.get('freq',''), '','','','', fy, pct])
                continue
            for j,cp in enumerate(cps):
                cp = dict(cp)
                rows.append([
                    f"L{emp.get('level',3)}" if j==0 else '',
                    emp.get('emp_code','') if j==0 else '',
                    emp['name'] if j==0 else '',
                    emp.get('dept','') if j==0 else '',
                    emp.get('role','') if j==0 else '',
                    mp['ref'] if j==0 else '',
                    mp['title'] if j==0 else '',
                    mp.get('target','') if j==0 else '',
                    mp.get('freq','') if j==0 else '',
                    cp['ref'], cp['title'], cp.get('target',''), cp.get('freq',''),
                    fy if j==0 else '', pct if j==0 else ''
                ])
    data = _xl_sheet(cols, rows)
    fname = f"Team_MPCP_Book_{fy or 'All'}_{_dt.now().strftime('%Y%m%d')}.xlsx"
    return _xl_response(data, fname)


# ── SECTOR SUMMARY EXCEL ───────────────────────────────────────────────────
@app.route('/api/export/sector_summary_excel')
def export_sector_summary_excel():
    from datetime import datetime as _dt
    fy  = request.args.get('fy','')
    db  = get_db()
    sectors = db.execute("SELECT * FROM sectors ORDER BY name").fetchall()
    cols = ['Sector','Employee','Level','Emp Code','MPs','CPs','Compliance%']
    sector_rows = _scored_rows(db, [fy] if fy else _all_fys(db))
    rows = []
    for sec in sectors:
        sec = dict(sec)
        emps = db.execute("""SELECT e.* FROM employees e
            JOIN emp_sectors es ON es.emp_id=e.id WHERE es.sector_id=? ORDER BY e.level,e.name""", (sec['id'],)).fetchall()
        if not emps:
            rows.append([sec['name'],'—','','','','','']); continue
        for j,emp in enumerate(emps):
            emp = dict(emp)
            mp_cnt = db.execute("SELECT COUNT(*) c FROM mp_owners WHERE emp_id=?",(emp['id'],)).fetchone()['c']
            cp_cnt = db.execute("SELECT COUNT(*) c FROM cp_owners WHERE emp_id=?",(emp['id'],)).fetchone()['c']
            fig = _figures(aggs.rolled(
                [r for r in sector_rows if r.get('emp_code') == emp.get('emp_code', '')]))
            pct = f"{fig['score_pct']}%" if fig['score_pct'] is not None else '—'
            rows.append([sec['name'] if j==0 else '', emp['name'], f"L{emp.get('level',3)}", emp.get('emp_code',''), mp_cnt, cp_cnt, pct])
    data = _xl_sheet(cols, rows)
    fname = f"Sector_Summary_{fy or 'All'}_{_dt.now().strftime('%Y%m%d')}.xlsx"
    return _xl_response(data, fname)


@app.route('/api/export/employee_mpcp_html/<eid>')
def export_employee_mpcp_html(eid):
    import datetime as _dt
    db  = get_db()
    emp = db.execute("SELECT * FROM employees WHERE id=?", (eid,)).fetchone()
    if not emp: return jsonify({'error':'Not found'}), 404
    emp = dict(emp)
    mps = db.execute("SELECT m.* FROM mps m JOIN mp_owners o ON o.mp_id=m.id WHERE o.emp_id=? ORDER BY m.ref", (eid,)).fetchall()

    rows_html = ''
    for mp in mps:
        mp = dict(mp)
        cps = db.execute("SELECT * FROM cps WHERE mp_id=? ORDER BY ref", (mp['id'],)).fetchall()
        cp_rows = ''.join(
            f'<tr><td style="padding:3px 6px;border:1px solid #e5e7eb;font-size:9px;color:#1d4ed8;font-family:monospace;white-space:nowrap">{dict(cp)["ref"]}</td>'
            f'<td style="padding:3px 6px;border:1px solid #e5e7eb;font-size:9px;color:#374151">{dict(cp)["title"]}</td>'
            f'<td style="padding:3px 6px;border:1px solid #e5e7eb;font-size:9px;text-align:center;white-space:nowrap">{dict(cp).get("target","—")}</td>'
            f'<td style="padding:3px 6px;border:1px solid #e5e7eb;font-size:9px;text-align:center">{dict(cp).get("freq","Monthly")}</td></tr>'
            for cp in cps)
        rows_html += (
            f'<tr style="background:#eef2ff;page-break-inside:avoid">'
            f'<td colspan="2" style="padding:4px 6px;border:1px solid #c7d2fe;font-weight:700;font-size:9.5px">'
            f'<span style="background:#0a1628;color:#fff;padding:1px 6px;border-radius:4px;font-size:8px;margin-right:6px;font-family:monospace">{mp["ref"]}</span>{mp["title"]}</td>'
            f'<td style="padding:4px 6px;border:1px solid #c7d2fe;font-size:9px;text-align:center;white-space:nowrap">{mp.get("target","—")}</td>'
            f'<td style="padding:4px 6px;border:1px solid #c7d2fe;font-size:9px;text-align:center">{mp.get("freq","Monthly")}</td></tr>{cp_rows}')

    html = f"""<!DOCTYPE html><html><head><meta charset="UTF-8"><style>
*{{box-sizing:border-box;margin:0;padding:0}}
body{{font-family:Arial,sans-serif;color:#0f1a2e;font-size:10px;padding:14px;width:190mm}}
.header{{display:flex;align-items:center;gap:10px;margin-bottom:10px;padding-bottom:8px;border-bottom:2px solid #0a1628}}
.avatar{{width:36px;height:36px;border-radius:50%;background:#0a1628;color:#fff;display:flex;align-items:center;justify-content:center;font-weight:700;font-size:13px;flex-shrink:0}}
h1{{font-size:14px;font-weight:700;color:#0a1628;margin-bottom:2px}}
.meta{{font-size:9px;color:#6b7a99}}
.badge{{display:inline-block;padding:1px 6px;border-radius:4px;font-size:8px;font-weight:700;margin-right:3px}}
.b-gray{{background:#f1f5f9;color:#475569}}
.b-blue{{background:#eff6ff;color:#1d4ed8}}
table{{width:100%;border-collapse:collapse;margin-top:8px;font-size:9px}}
thead th{{background:#0a1628;color:#fff;padding:5px 6px;text-align:left;font-size:9px;font-weight:700}}
thead th:nth-child(3),thead th:nth-child(4){{width:90px;text-align:center}}
.footer{{margin-top:8px;font-size:8px;color:#9ca3af;text-align:right;border-top:1px solid #e5e7eb;padding-top:4px}}
.no-print{{margin-bottom:8px}}
@page{{size:A4 portrait;margin:10mm}}
@media print{{
  .no-print{{display:none!important}}
  body{{padding:0;width:190mm}}
  *{{-webkit-print-color-adjust:exact!important;print-color-adjust:exact!important}}
  tr{{page-break-inside:avoid}}
}}
.tab-bar{{display:flex;gap:4px;margin-bottom:20px;border-bottom:2px solid #EEEEEE;padding-bottom:0}}
.tab-btn{{font-family:'Montserrat',sans-serif;font-size:11px;font-weight:700;padding:8px 18px;border:none;background:none;cursor:pointer;color:#777;border-bottom:3px solid transparent;margin-bottom:-2px;text-transform:uppercase;letter-spacing:.3px}}
.tab-btn.active{{color:#ED1C24;border-bottom-color:#ED1C24}}
.tab-btn:hover{{color:#ED1C24}}
.tab-panel{{display:none}}.tab-panel.active{{display:block}}
.audit-table td{{font-size:11px;padding:8px 12px}}
.audit-action{{font-family:'Montserrat',sans-serif;font-weight:700;font-size:10px;padding:2px 7px;border-radius:3px;background:#F0FDF4;color:#166534}}
.audit-action.login{{background:#EFF6FF;color:#1D4ED8}}
.audit-action.delete,.audit-action.disable{{background:#FFF0F0;color:#ED1C24}}
.audit-action.edit{{background:#FFFBEB;color:#92400E}}
</style></head><body>
<div class="no-print">
  <button onclick="window.print()" style="padding:5px 14px;background:#1d4ed8;color:#fff;border:none;border-radius:6px;cursor:pointer;font-size:11px">&#128438; Print / Save PDF (A4)</button>
</div>
<div class="header">
  <div class="avatar">{"".join(w[0] for w in emp["name"].split()[:2]).upper()}</div>
  <div style="flex:1">
    <h1>{emp["name"]}</h1>
    <div class="meta" style="margin-bottom:4px">{emp.get("role","") or emp.get("dept","")}</div>
    <div>
      <span class="badge b-gray">{emp.get("emp_code","—")}</span>
      <span class="badge b-gray">Level {emp.get("level","")}</span>
      <span class="badge b-blue">{len(mps)} MPs &middot; {sum(1 for mp in mps for _ in db.execute("SELECT id FROM cps WHERE mp_id=?", (dict(mp)["id"],)).fetchall())} CPs</span>
    </div>
  </div>
  <div style="text-align:right;font-size:8px;color:#9ca3af">MPCP Framework<br>Sipradi Trading Pvt. Ltd.<br>{_dt.datetime.now().strftime("%d %b %Y")}</div>
</div>
<table>
  <thead><tr><th>Ref</th><th>Managing Point / Checking Point</th><th style="text-align:center">Target / SLA</th><th style="text-align:center">Frequency</th></tr></thead>
  <tbody>{rows_html or '<tr><td colspan="4" style="padding:16px;text-align:center;color:#9ca3af;font-style:italic">No MPs assigned</td></tr>'}</tbody>
</table>
<div class="footer">Confidential · MPCP System · Sipradi Trading Pvt. Ltd. · Generated {_dt.datetime.now().strftime("%d %b %Y %H:%M")}</div>
</body></html>"""
    return html, 200, {'Content-Type': 'text/html; charset=utf-8'}





# ══════════════════════════════════════════════════════════════════════════
# AUTH ROUTES
# ══════════════════════════════════════════════════════════════════════════

CHANGE_PW_HTML = """<!DOCTYPE html><html><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Change Password &mdash; MPCP</title>
<link href="https://fonts.googleapis.com/css2?family=Montserrat:wght@500;600;700;800&display=swap" rel="stylesheet">
<style>
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:'Montserrat',sans-serif;background:#F4F4F4;min-height:100vh;display:flex;flex-direction:column;align-items:center;justify-content:center}
.wrapper{width:420px;max-width:95vw}
.brand{text-align:center;margin-bottom:20px}
.brand h1{font-size:16px;font-weight:800;color:#1A1A1A;margin-bottom:4px}
.brand p{font-size:11px;color:#666}
.notice{background:#FFFBEB;border-left:4px solid #D97706;color:#78350F;padding:10px 14px;border-radius:3px;font-size:12px;margin-bottom:16px;line-height:1.5}
.card{background:#fff;border-radius:4px;border:1px solid #DDDDDD;padding:28px;box-shadow:0 2px 8px rgba(0,0,0,.08)}
.fg{margin-bottom:16px}
.fg label{display:block;font-size:10px;font-weight:700;color:#555;margin-bottom:6px;text-transform:uppercase;letter-spacing:.5px}
.fg input{width:100%;padding:10px 12px;border:1.5px solid #DDDDDD;border-radius:3px;font-size:13px;font-family:'Montserrat',sans-serif}
.fg input:focus{border-color:#ED1C24;outline:none}
.fg input[aria-invalid=true]{border-color:#C1121F}
.ferr{color:#C1121F;font-size:11px;margin-top:5px;font-weight:600}
.rules{font-size:11px;color:#555;margin:-6px 0 16px;line-height:1.6}
.btn{width:100%;padding:12px;background:#ED1C24;color:#fff;border:none;border-radius:3px;font-family:'Montserrat',sans-serif;font-size:12px;font-weight:700;cursor:pointer;text-transform:uppercase;letter-spacing:.5px;margin-top:4px}
.btn:hover{background:#C1121F}
.foot{text-align:center;margin-top:20px;font-size:10px;color:#888}
.back{display:block;text-align:center;margin-top:14px;font-size:11px;color:#ED1C24;text-decoration:none;font-weight:600}
</style></head><body>
<div class="wrapper">
  <div class="brand">
    <h1>&#128274; Change Password</h1>
    <p>Signed in as {{ username }}</p>
  </div>
  {% if forced %}<div class="notice" role="status">Your password must be changed before you continue (security update).</div>{% endif %}
  <div class="card">
    <form method="POST" action="/change_password" novalidate>
      <input type="hidden" name="csrf_token" value="{{ csrf_token }}">
      <div class="fg">
        <label for="cur">Current password</label>
        <input id="cur" type="password" name="current_password" autocomplete="current-password" required
               {% if errors.current %}aria-invalid="true" aria-describedby="e-cur"{% endif %}>
        {% if errors.current %}<div class="ferr" id="e-cur" role="alert">{{ errors.current }}</div>{% endif %}
      </div>
      <div class="fg">
        <label for="new">New password</label>
        <input id="new" type="password" name="new_password" autocomplete="new-password" required
               {% if errors.new %}aria-invalid="true" aria-describedby="e-new"{% endif %}>
        {% if errors.new %}<div class="ferr" id="e-new" role="alert">{{ errors.new }}</div>{% endif %}
      </div>
      <div class="rules">At least 10 characters, and not the same as your username.</div>
      <div class="fg">
        <label for="conf">Confirm new password</label>
        <input id="conf" type="password" name="confirm_password" autocomplete="new-password" required
               {% if errors.confirm %}aria-invalid="true" aria-describedby="e-conf"{% endif %}>
        {% if errors.confirm %}<div class="ferr" id="e-conf" role="alert">{{ errors.confirm }}</div>{% endif %}
      </div>
      <button class="btn" type="submit">Change password &rarr;</button>
    </form>
  </div>
  {% if not forced %}<a href="/" class="back">&#8592; Back to the app</a>{% endif %}
  <form method="POST" action="/logout"><input type="hidden" name="csrf_token" value="{{ csrf_token }}">
    <button type="submit" class="back" style="background:none;border:0;cursor:pointer;font:inherit">Sign out</button></form>
  <div class="foot">&copy; Govinda Upadhyay &mdash; MPCP Management V 3.1</div>
</div>
</body></html>"""


def _set_password(user_id, new_pw):
    m = get_master_conn()
    m.execute("UPDATE users SET password_hash=?, must_change_password=0, failed_logins=0, locked_until='' WHERE id=?",
              (hash_password(new_pw), user_id))
    m.commit()


@app.route('/change_password', methods=['GET','POST'])
def change_password_page():
    u = current_user()
    errors = {}
    if request.method == 'POST':
        cur_pw   = request.form.get('current_password','')
        new_pw   = request.form.get('new_password','')
        conf_pw  = request.form.get('confirm_password','')
        m = get_master_conn()
        row = m.execute("SELECT * FROM users WHERE id=? AND active=1", (u['id'],)).fetchone()
        if not row or not verify_password(cur_pw, row['password_hash']):
            errors['current'] = 'Current password is incorrect.'
        rule = password_problem(new_pw, u.get('username'))
        if rule:
            errors['new'] = rule
        elif row and verify_password(new_pw, row['password_hash']):
            errors['new'] = 'The new password must be different from the current one.'
        if new_pw != conf_pw:
            errors['confirm'] = 'The two new passwords do not match.'
        if not errors:
            was_forced = bool(row['must_change_password'])
            _set_password(u['id'], new_pw)
            log_audit('PASSWORD_CHANGE', 'user', u['id'], 'Self-service password change')
            fresh = dict(u); fresh['must_change'] = False
            session['mpcp_user'] = fresh
            if was_forced:
                session['show_release_note'] = True
            return redirect('/')
    return render_template_string(CHANGE_PW_HTML, errors=errors, username=u.get('username', ''),
                                  forced=bool(u.get('must_change'))), (400 if errors else 200)


LOGIN_HTML = """<!DOCTYPE html><html><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>MPCP Management System — Sipradi Trading</title>
<link href="https://fonts.googleapis.com/css2?family=Montserrat:wght@400;600;700;800&family=Roboto:wght@400;500&display=swap" rel="stylesheet">
<style>
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:'Roboto',sans-serif;background:#F4F4F4;min-height:100vh;display:flex;flex-direction:column;align-items:center;justify-content:center}
.top-bar{display:none}

.wrapper{width:420px;margin-top:0}
.brand{text-align:center;margin-bottom:28px}
.brand-logo{width:64px;height:64px;background:#ED1C24;border-radius:8px;display:flex;align-items:center;justify-content:center;margin:0 auto 14px;font-size:28px}
.brand h1{font-family:'Montserrat',sans-serif;font-size:22px;font-weight:800;color:#2E2E2E;letter-spacing:-.5px}
.brand p{font-size:12px;color:#777;margin-top:4px;font-weight:500}
.card{background:#fff;border-radius:6px;padding:36px;box-shadow:0 4px 20px rgba(0,0,0,.10);border-top:4px solid #ED1C24}
.fg{margin-bottom:18px}
label{display:block;font-family:'Montserrat',sans-serif;font-size:10px;font-weight:700;color:#777;margin-bottom:6px;text-transform:uppercase;letter-spacing:.7px}
input{width:100%;padding:11px 14px;border:1.5px solid #DDDDDD;border-radius:4px;font-size:14px;font-family:'Roboto',sans-serif;color:#2E2E2E;outline:none;transition:.2s}
input:focus{border-color:#ED1C24;box-shadow:0 0 0 3px rgba(215,25,32,.08)}
.btn{width:100%;padding:13px;background:#ED1C24;color:#fff;border:none;border-radius:4px;font-size:13px;font-family:'Montserrat',sans-serif;font-weight:700;cursor:pointer;margin-top:4px;transition:.2s;letter-spacing:.5px;text-transform:uppercase}
.btn:hover{background:#C1121F}
.err{background:#FFF5F5;border:1px solid #FECACA;color:#ED1C24;padding:10px 14px;border-radius:4px;font-size:12px;margin-bottom:16px;font-weight:500}
.foot{text-align:center;margin-top:20px;font-size:10px;color:#aaa;font-family:'Montserrat',sans-serif;letter-spacing:.3px}
.divider{border:none;border-top:1px solid #DDDDDD;margin:16px 0}
.tab-bar{display:flex;gap:4px;margin-bottom:20px;border-bottom:2px solid #EEEEEE;padding-bottom:0}
.tab-btn{font-family:'Montserrat',sans-serif;font-size:11px;font-weight:700;padding:8px 18px;border:none;background:none;cursor:pointer;color:#777;border-bottom:3px solid transparent;margin-bottom:-2px;text-transform:uppercase;letter-spacing:.3px}
.tab-btn.active{color:#ED1C24;border-bottom-color:#ED1C24}
.tab-btn:hover{color:#ED1C24}
.tab-panel{display:none}.tab-panel.active{display:block}
.audit-table td{font-size:11px;padding:8px 12px}
.audit-action{font-family:'Montserrat',sans-serif;font-weight:700;font-size:10px;padding:2px 7px;border-radius:3px;background:#F0FDF4;color:#166534}
.audit-action.login{background:#EFF6FF;color:#1D4ED8}
.audit-action.delete,.audit-action.disable{background:#FFF0F0;color:#ED1C24}
.audit-action.edit{background:#FFFBEB;color:#92400E}
</style></head><body>

<div class="wrapper">
  <div class="brand">
    <div class="brand-logo">&#128200;</div>
    <h1>MPCP Management System</h1>
    <p>Manpower Compliance & Performance Control</p>
  </div>
  <div class="card">
    {% if error %}<div class="err" role="alert">&#9888;&nbsp; {{ error }}</div>{% endif %}
    <form method="POST" action="/login">
      <div class="fg">
        <label>Username</label>
        <input type="text" name="username" placeholder="Enter your username" autofocus required value="{{ prefill_username }}">
      </div>
      <div class="fg">
        <label>Password</label>
        <input type="password" name="password" placeholder="Enter your password" required>
      </div>
      <button class="btn" type="submit">Sign In &rarr;</button>
    </form>
    <div style="text-align:center;margin-top:12px;font-size:11px;color:#666">Forgot your password? Ask your administrator to reset it.</div>
  </div>
  <div class="foot">&copy; Govinda Upadhyay &mdash; MPCP Management V 3.0</div>
</div>
</body></html>"""
LOGIN_FAIL_MSG = 'Invalid username or password'


def _locked_msg(minutes):
    return f'Too many attempts. Try again in {max(1, int(minutes))} minutes, or ask an administrator.'


def _now():
    return datetime.datetime.now()


def _login_attempt(ip, username):
    """Return (user_row or None, error message or None). Limits: 5 failures per
    username lock it for 15 minutes; a much higher per-IP limit (office NAT);
    unknown usernames behave the same as known ones."""
    m = get_master_conn()
    since = (_now() - datetime.timedelta(minutes=CFG.LOGIN_LOCK_MINUTES)).isoformat()
    ip_fails = m.execute("SELECT COUNT(*) FROM login_attempts WHERE ip=? AND ok=0 AND ts>?", (ip, since)).fetchone()[0]
    if ip_fails >= CFG.LOGIN_IP_MAX_ATTEMPTS:
        return None, _locked_msg(CFG.LOGIN_LOCK_MINUTES)
    user = m.execute("SELECT u.*, d.name dept_name FROM users u LEFT JOIN departments d ON d.code=u.dept_code "
                     "WHERE u.username=? AND u.active=1", (username,)).fetchone()
    if user and user['locked_until'] and user['locked_until'] > _now().isoformat():
        left = (datetime.datetime.fromisoformat(user['locked_until']) - _now()).total_seconds() / 60
        return None, _locked_msg(left + 0.99)
    if not user:
        n = m.execute("SELECT COUNT(*) FROM login_attempts WHERE username=? AND ok=0 AND ts>?",
                      (username, since)).fetchone()[0]
        if n >= CFG.LOGIN_MAX_ATTEMPTS:
            return None, _locked_msg(CFG.LOGIN_LOCK_MINUTES)
    return user, None


def _record_attempt(ip, username, ok, user=None):
    m = get_master_conn()
    m.execute("INSERT INTO login_attempts(ip,username,ts,ok) VALUES(?,?,?,?)", (ip, username, _now().isoformat(), 1 if ok else 0))
    if user is not None:
        if ok:
            m.execute("UPDATE users SET failed_logins=0, locked_until='' WHERE id=?", (user['id'],))
        else:
            fails = (user['failed_logins'] or 0) + 1
            if fails >= CFG.LOGIN_MAX_ATTEMPTS:
                until = (_now() + datetime.timedelta(minutes=CFG.LOGIN_LOCK_MINUTES)).isoformat(timespec='seconds')
                m.execute("UPDATE users SET failed_logins=0, locked_until=?, lock_count=lock_count+1 WHERE id=?",
                          (until, user['id']))
            else:
                m.execute("UPDATE users SET failed_logins=? WHERE id=?", (fails, user['id']))
    m.commit()


LOGIN_DELAY_S = float(os.environ.get('MPCP_LOGIN_DELAY_S', '1'))


@app.route('/login', methods=['GET','POST'])
def login():
    error = None
    status = 200
    if request.method == 'POST':
        username = request.form.get('username','').strip().lower()
        password = request.form.get('password','')
        ip = request.remote_addr or ''
        user, error = _login_attempt(ip, username)
        if not error:
            if user and verify_password(password, user['password_hash']):
                _record_attempt(ip, username, True, user)
                session.clear()
                session.permanent = True
                session['csrf'] = secrets.token_urlsafe(32)
                session['mpcp_user'] = {
                    'id': user['id'], 'username': user['username'], 'full_name': user['full_name'],
                    'role': user['role'], 'dept_code': user['dept_code'],
                    'dept_name': user['dept_name'] or 'All Departments', 'emp_code': user['emp_code'] or '',
                    'employee_id': user['employee_id'], 'active_dept': user['dept_code'],
                    'must_change': bool(user['must_change_password']),
                }
                log_audit('LOGIN', 'user', user['id'], 'Login: ' + user['username'] + ' role=' + user['role'])
                return redirect('/change_password' if user['must_change_password'] else '/')
            _record_attempt(ip, username, False, user)
            log_audit('LOGIN_FAIL', 'user', user['id'] if user else '', f'Failed login for {username!r} from {ip}')
            if user and (user['lock_count'] or 0) > 0 and LOGIN_DELAY_S:
                import time
                time.sleep(min(user['lock_count'], 3) * LOGIN_DELAY_S)  # progressive delay
            user2, lock_err = _login_attempt(ip, username)
            error = lock_err or LOGIN_FAIL_MSG
        status = 401
    return render_template_string(LOGIN_HTML, error=error, prefill_username='',
                                  year=datetime.datetime.now().year), status

@app.route('/logout', methods=['POST'])
def logout():
    u = current_user()
    if u:
        log_audit("LOGOUT", "user", u.get('id', ''), "User logged out")
    session.clear()
    return redirect('/login')


def _provisional_state(db):
    """Why this department's scores are still provisional, or None when they are not.

    Phase 1 (step 1.12) hardcoded this to True until the scoring policy shipped.
    The policy is approved, so the banner now states what is actually outstanding
    and clears itself when it is done — which is the Phase 2 gate, visible:

      * every live CP has a tolerance (OD-S1 c / OD-S6), and
      * every stored result carries the figure the service computed for it,
        i.e. `tools/rescore.py --apply` has run since the rules were set.
    """
    incomplete = db.execute('SELECT COUNT(*) FROM cps WHERE deleted_at IS NULL '
                            'AND (tolerance_pct IS NULL OR direction IS NULL)').fetchone()[0]
    if incomplete:
        return {'reason': 'tolerance_unset', 'cps': incomplete,
                'text': f'{incomplete} checking point(s) have no scoring rule set, so they '
                        f'produce no score. Set them in Master Setup → CPs.'}
    # only results the current rules *can* score: a row whose CP still has an
    # unreadable target is a known gap that running the tool again would not fix,
    # so counting it here would leave the banner up for ever
    stale = db.execute(
        'SELECT COUNT(*) FROM perf p JOIN cps c ON c.id = p.cp_id '
        'WHERE p.score_pct IS NULL AND p.actual_val IS NOT NULL '
        "  AND c.tolerance_pct IS NOT NULL AND c.direction IS NOT NULL "
        "  AND (c.target_val IS NOT NULL OR c.direction = 'range')").fetchone()[0]
    if stale:
        return {'reason': 'not_rescored', 'results': stale,
                'text': f'{stale} recorded result(s) have not been scored under the approved '
                        f'rules yet. An administrator runs tools/rescore.py to bring them up to date.'}
    return None


@app.route('/api/auth/me')
def auth_me():
    u = dict(current_user())
    u['system_role'] = perm.system_role(u.get('role'))
    u['capabilities'] = sorted(perm.caps_for(u.get('role')))
    u['csrf'] = session.get('csrf', '')
    u['release_note'] = bool(session.get('show_release_note'))
    # a master_admin who has not picked a department yet gets the picker first, and
    # there is no department database to ask about their scores
    u['provisional'] = (_provisional_state(get_db())
                        if (u.get('active_dept') or u.get('dept_code')) else None)
    return jsonify(u)


@app.route('/api/auth/release_note_seen', methods=['POST'])
def release_note_seen():
    session.pop('show_release_note', None)
    return jsonify({'ok': True})

@app.route('/api/auth/switch_dept', methods=['POST'])
def switch_dept():
    dept = ((request.json or {}).get('dept_code') or '').strip().lower()
    name = None
    if dept:
        db = get_master_conn()
        row = db.execute("SELECT name, active FROM departments WHERE code=?", (dept,)).fetchone()
        if not row: raise ApiError('not_found', f'Department {dept} not found')
        if not row['active']: raise ApiError('department_inactive', f'Department {dept} is not active')
        name = row['name']
    u = session['mpcp_user'].copy()
    u['active_dept'] = dept or None
    u['active_dept_name'] = name
    session['mpcp_user'] = u
    return jsonify({'ok':True,'active_dept':dept, 'active_dept_name': name})

# ── DEPARTMENT MANAGEMENT (master_admin only) ──────────────────────────────
def _init_dept_db(path):
    migrations.migrate_new_department(CFG, path)


@app.route('/api/departments', methods=['GET','POST'])
def departments_api():
    db = get_master_conn()
    if request.method == 'GET':
        rows = R(db.execute("SELECT * FROM departments ORDER BY name").fetchall())
        for r in rows:
            r['user_count'] = db.execute(
                "SELECT COUNT(*) c FROM users WHERE dept_code=? AND active=1", (r['code'],)).fetchone()['c']
        return jsonify(rows)
    d = request.json or {}
    if not d.get('code') or not d.get('name'):
        return json_error('code and name required')
    code = d['code'].strip().lower().replace(' ', '_')
    path = get_dept_db_path(code)  # validates the code
    if code == 'master':
        raise ApiError('bad_request', "'master' is reserved")
    if db.execute("SELECT 1 FROM departments WHERE code=?", (code,)).fetchone():
        raise ApiError('duplicate_ref', f'Department code {code} already exists', value=code)
    did = uid()
    db.execute("INSERT INTO departments(id,code,name,active,created_at) VALUES(?,?,?,?,?)",
               (did, code, d['name'], 1, datetime.datetime.now().isoformat()))
    db.commit()
    _init_dept_db(path)
    log_audit("DEPT_CREATE", "department", did, f"Created department {code}", dept_code=code)
    return jsonify({'id': did, 'code': code})

@app.route('/api/departments/<did>', methods=['PUT','DELETE'])
def department_api(did):
    db = get_master_conn()
    row = db.execute("SELECT * FROM departments WHERE id=?", (did,)).fetchone()
    if not row:
        raise ApiError('not_found', 'Department not found')
    code = row['code']
    if request.method == 'DELETE':
        # 1.3: deactivate (department and its users); the DB file and history stay.
        if request.args.get('remove') == '1':
            path = get_dept_db_path(code)
            n = 0
            if os.path.exists(path):
                c = dbcore.connect(path)
                try: n = c.execute("SELECT COUNT(*) FROM perf").fetchone()[0]
                finally: c.close()
            if n:
                raise ApiError('has_history', f'Department {code} has {n} performance rows; it can only be deactivated',
                               rows=n)
            require_confirm(code)
            backup_id = take_backup('pre-delete', f'before removing department {code}')
            db.execute("DELETE FROM departments WHERE id=?", (did,))
            db.execute("UPDATE users SET active=0 WHERE dept_code=?", (code,))
            db.commit()
            if os.path.exists(path):
                os.replace(path, os.path.join(CFG.BACKUP_DIR, f'{code}.removed-{datetime.datetime.now():%Y%m%d-%H%M%S}.db'))
            log_audit("DEPT_REMOVE", "department", did, f"Removed empty department {code} (backup {backup_id})",
                      dept_code=code, old=dict(row))
            return jsonify({'ok': True, 'removed': True, 'backup_id': backup_id})
        now = datetime.datetime.now().isoformat(timespec='seconds')
        db.execute("UPDATE departments SET active=0, deactivated_at=? WHERE id=?", (now, did))
        db.execute("UPDATE users SET active=0 WHERE dept_code=?", (code,))
        db.commit()
        log_audit("DEPT_DEACTIVATE", "department", did, f"Deactivated department {code} and its users",
                  dept_code=code, old=dict(row))
        return jsonify({"ok": True, "deactivated": True})
    d = request.json or {}
    active = 1 if d.get('active', True) else 0
    db.execute("UPDATE departments SET name=?, active=?, deactivated_at=? WHERE id=?",
               (d.get('name') or row['name'], active, None if active else datetime.datetime.now().isoformat(timespec='seconds'), did))
    db.commit()
    log_audit("DEPT_UPDATE", "department", did, "Updated department", dept_code=code, old=dict(row), new=d)
    return jsonify({'ok':True})

# ── USER MANAGEMENT (master_admin + dept_admin) ────────────────────────────
USER_COLS = ("u.id,u.username,u.full_name,u.role,u.dept_code,u.emp_code,u.employee_id,u.active,u.created_at,"
             "u.locked_until,u.must_change_password,d.name dept_name")


def _check_manage(actor, target_dept, target_role):
    if not perm.can_manage_user(actor, target_dept, target_role):
        raise ApiError('forbidden_capability',
                       'Only a master_admin can manage master_admins or users of other departments',
                       capability='users.manage_all', granted_by='master_admin')


def create_user(actor, d):
    role = d.get('role') or 'user'
    if role not in perm.ASSIGNABLE_ROLES:
        raise ApiError('bad_request', f'Invalid role {role}')
    dept_code = (d.get('dept_code') or '').strip() or None
    if not is_master_admin(actor):
        dept_code = actor.get('dept_code')
    _check_manage(actor, dept_code, role)
    username = (d.get('username') or '').strip().lower()
    if not username or not d.get('full_name'):
        raise ApiError('bad_request', 'Username and full name are required')
    rule = password_problem(d.get('password', ''), username)
    if rule:
        raise ApiError('bad_request', rule)
    m = get_master_conn()
    if m.execute("SELECT 1 FROM users WHERE username=?", (username,)).fetchone():
        raise ApiError('duplicate_ref', f'Username {username} already exists', value=username)
    new_id = uid()
    m.execute("INSERT INTO users(id,username,password_hash,full_name,role,dept_code,emp_code,active,created_at,"
              "must_change_password) VALUES(?,?,?,?,?,?,?,?,?,?)",
              (new_id, username, hash_password(d['password']), d['full_name'], role, dept_code,
               (d.get('emp_code') or '').strip(), 1, datetime.datetime.now().isoformat(), 1))
    m.commit()
    log_audit('USER_CREATE', 'user', new_id, f'Created {username} role={role} dept={dept_code}',
              new={'username': username, 'role': role, 'dept_code': dept_code})
    _post_migration_fixups_link_one(new_id)
    return new_id


def _post_migration_fixups_link_one(user_id):
    """Link a user to its employee by id (emp_code match among active employees)."""
    m = get_master_conn()
    u = m.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
    if not u or not u['emp_code'] or not u['dept_code']:
        if u and not u['emp_code']:
            m.execute("UPDATE users SET employee_id=NULL WHERE id=?", (user_id,)); m.commit()
        return
    path = get_dept_db_path(u['dept_code'])
    if not os.path.exists(path):
        return
    d = dbcore.connect(path)
    try:
        hits = d.execute("SELECT id FROM employees WHERE emp_code=? AND deleted_at IS NULL", (u['emp_code'],)).fetchall()
    finally:
        d.close()
    m.execute("UPDATE users SET employee_id=? WHERE id=?", (hits[0]['id'] if len(hits) == 1 else None, user_id))
    m.commit()


def update_user(actor, uid2, d):
    m = get_master_conn()
    target = m.execute("SELECT * FROM users WHERE id=?", (uid2,)).fetchone()
    if not target: raise ApiError('not_found', 'User not found')
    _check_manage(actor, target['dept_code'], target['role'])
    role = d.get('role', target['role'])
    if role not in perm.ASSIGNABLE_ROLES:
        raise ApiError('bad_request', f'Invalid role {role}')
    dept = d.get('dept_code', target['dept_code']) if is_master_admin(actor) else target['dept_code']
    _check_manage(actor, dept, role)
    pw_hash, must = target['password_hash'], target['must_change_password']
    if d.get('password'):
        rule = password_problem(d['password'], target['username'])
        if rule: raise ApiError('bad_request', rule)
        pw_hash, must = hash_password(d['password']), 1
    username = (d.get('username') or target['username']).strip().lower()
    if username != target['username'] and m.execute("SELECT 1 FROM users WHERE username=? AND id<>?", (username, uid2)).fetchone():
        raise ApiError('duplicate_ref', f'Username {username} already exists')
    m.execute("UPDATE users SET username=?,full_name=?,role=?,dept_code=?,emp_code=?,active=?,password_hash=?,"
              "must_change_password=? WHERE id=?",
              (username, d.get('full_name', target['full_name']), role, dept or None,
               d.get('emp_code', target['emp_code']), 1 if d.get('active', bool(target['active'])) else 0,
               pw_hash, must, uid2))
    m.commit()
    log_audit('USER_EDIT', 'user', uid2, f'Edited {username}', old={k: target[k] for k in ('role', 'dept_code', 'emp_code', 'active')},
              new={'role': role, 'dept_code': dept, 'emp_code': d.get('emp_code', target['emp_code'])})
    _post_migration_fixups_link_one(uid2)


@app.route('/api/users', methods=['GET','POST'])
def users_api():
    u = current_user()
    db = get_master_conn()
    if request.method == 'GET':
        if is_master_admin(u):
            rows = R(db.execute(f"SELECT {USER_COLS} FROM users u LEFT JOIN departments d ON d.code=u.dept_code "
                                "ORDER BY u.dept_code,u.full_name").fetchall())
        else:
            rows = R(db.execute(f"SELECT {USER_COLS} FROM users u LEFT JOIN departments d ON d.code=u.dept_code "
                                "WHERE u.dept_code=? ORDER BY u.full_name", (u['dept_code'],)).fetchall())
        return jsonify(rows)
    return jsonify({'id': create_user(u, request.json or {})})

@app.route('/api/users/<uid2>', methods=['PUT','DELETE'])
def user_api(uid2):
    u = current_user()
    db = get_master_conn()
    target = db.execute("SELECT * FROM users WHERE id=?", (uid2,)).fetchone()
    if not target: raise ApiError('not_found', 'User not found')
    _check_manage(u, target['dept_code'], target['role'])
    if request.method == 'DELETE':
        if uid2 == u['id']:
            raise ApiError('bad_request', 'You cannot deactivate your own account')
        db.execute("UPDATE users SET active=0 WHERE id=?", (uid2,))
        db.commit()
        log_audit('USER_DISABLE', 'user', uid2, f"Deactivated {target['username']}")
        return jsonify({'ok':True})
    update_user(u, uid2, request.json or {})
    return jsonify({'ok':True})

@app.route('/api/master/summary')
def master_summary():
    err = require_role('master_admin')
    if err: return err
    db_m = get_master_conn()
    depts = R(db_m.execute("SELECT * FROM departments WHERE active=1").fetchall())
    db_m.close()
    summary = []
    for dept in depts:
        path = get_dept_db_path(dept['code'])
        if not os.path.exists(path):
            summary.append({**dept,'employees':0,'mps':0,'cps':0,'compliance':None})
            continue
        d = sqlite3.connect(path); d.row_factory=sqlite3.Row
        emps = d.execute("SELECT COUNT(*) c FROM employees").fetchone()['c']
        mps  = d.execute("SELECT COUNT(*) c FROM mps").fetchone()['c']
        cps  = d.execute("SELECT COUNT(*) c FROM cps").fetchone()['c']
        # Phase 2b: the policy figure, not the status share (D10). Every FY the
        # department has data for, because a cross-department summary has no FY.
        fig = _figures(aggs.rolled(_scored_rows(d, _all_fys(d))))
        d.close()
        summary.append({**dept, 'employees': emps, 'mps': mps, 'cps': cps,
                        'compliance': fig['score_pct'], **fig})
    return jsonify(summary)


# ── MASTERS DEFAULT SEED ───────────────────────────────────────────────────

# ── MASTERS API ─────────────────────────────────────────────────────────────
@app.route('/api/masters', methods=['GET'])
def masters_api_get():
    db = get_master_conn()
    rows = R(db.execute("SELECT * FROM masters WHERE active=1 ORDER BY category,sort_order,value").fetchall())
    db.close()
    return jsonify(rows)

@app.route('/api/masters/<category>', methods=['GET'])
def masters_by_category(category):
    if not current_user(): return jsonify({'error':'Not authenticated'}), 401
    db = get_master_conn()
    rows = R(db.execute("SELECT * FROM masters WHERE category=? AND active=1 ORDER BY sort_order,value",(category,)).fetchall())
    db.close()
    return jsonify(rows)

@app.route('/api/masters', methods=['POST'])
def masters_api_create():
    err = require_role('master_admin')
    if err: return err
    d = request.json or {}
    if not d.get('category') or not d.get('value'):
        return json_error('category and value required')
    db = get_master_conn()
    mid = uid()
    try:
        db.execute("INSERT INTO masters(id,category,value,label,sort_order) VALUES(?,?,?,?,?)",
                  (mid,d['category'],d['value'],d.get('label',d['value']),d.get('sort_order',0)))
        db.commit()
    except Exception as e:
        db.close()
        return json_error('Value already exists in this category')
    db.close()
    log_audit('MASTER_CREATE','masters',mid,f"{d['category']}: {d['value']}")
    return jsonify({'ok':True,'id':mid})

@app.route('/api/masters/<mid>', methods=['PUT'])
def masters_api_update(mid):
    err = require_role('master_admin')
    if err: return err
    d = request.json or {}
    db = get_master_conn()
    db.execute("UPDATE masters SET value=?,label=?,sort_order=? WHERE id=?",
              (d.get('value'),d.get('label',''),d.get('sort_order',0),mid))
    db.commit(); db.close()
    log_audit('MASTER_UPDATE','masters',mid,f"Updated: {d.get('value')}")
    return jsonify({'ok':True})

@app.route('/api/masters/<mid>', methods=['DELETE'])
def masters_api_delete(mid):
    err = require_role('master_admin')
    if err: return err
    db = get_master_conn()
    db.execute("DELETE FROM masters WHERE id=?", (mid,))
    db.commit(); db.close()
    log_audit('MASTER_DELETE','masters',mid,'Deleted master item')
    return jsonify({'ok':True})

# ── ADMIN PANEL ────────────────────────────────────────────────────────────
ADMIN_HTML = """<!DOCTYPE html><html lang="en"><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>MPCP Admin Panel</title>
<link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800;900&family=JetBrains+Mono:wght@400;600&display=swap" rel="stylesheet">
<style>
:root{
  --red:#FF2D3A;--red-dark:#D91F2A;--red-light:rgba(255,45,58,.1);
  --blue:#2D9EFF;--blue-dark:#1A7FD4;--blue-light:rgba(45,158,255,.1);
  --green:#10DF8A;--amber:#FFB020;--violet:#8B5CF6;--pink:#FF4DC4;
  --bg:#0A0E1A;--bg-2:#0F1422;--bg-3:#141828;
  --surface:#1A1F30;--surface-2:#1F253A;--surface-3:#252B40;
  --border:rgba(255,255,255,.08);--border-light:rgba(255,255,255,.05);
  --border-glow:rgba(45,158,255,.25);
  --text:#F0F4FF;--text-2:#B8C4E0;--muted:#6B7A9F;
  --radius:8px;
  --shadow:0 2px 8px rgba(0,0,0,.4);
  --shadow-md:0 4px 24px rgba(0,0,0,.5);
  --font:'Inter',sans-serif;--font-mono:'JetBrains Mono',monospace;
}
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:var(--font);background:var(--bg);color:var(--text);font-size:13px;min-height:100vh;
  background-image:linear-gradient(rgba(45,158,255,.03) 1px,transparent 1px),linear-gradient(90deg,rgba(45,158,255,.03) 1px,transparent 1px);
  background-size:40px 40px;-webkit-font-smoothing:antialiased}
.topbar{background:linear-gradient(180deg,rgba(15,18,32,.98) 0%,rgba(10,14,26,.98) 100%);border-bottom:1px solid var(--border);padding:0 24px;height:54px;display:flex;align-items:center;justify-content:space-between;position:sticky;top:0;z-index:200;backdrop-filter:blur(20px);box-shadow:0 4px 32px rgba(0,0,0,.6),0 1px 0 rgba(45,158,255,.15)}
.topbar-logo{display:flex;align-items:center;gap:10px}
.topbar-logo .icon{width:32px;height:32px;background:linear-gradient(135deg,var(--red),#FF8C42);border-radius:8px;display:flex;align-items:center;justify-content:center;font-size:16px}
.topbar-logo .name{font-weight:800;font-size:15px;letter-spacing:-.3px;color:#fff}
.topbar-logo .name em{background:linear-gradient(135deg,#FF2D3A,#FF8C42);-webkit-background-clip:text;-webkit-text-fill-color:transparent;background-clip:text;font-style:normal}
.topbar-logo .sub{font-size:10px;color:var(--muted);font-family:var(--font-mono);letter-spacing:.5px}
.topbar-actions{display:flex;gap:8px;align-items:center}
.tbtn{font-size:11px;font-weight:600;padding:6px 14px;border-radius:6px;border:1px solid var(--border);background:rgba(255,255,255,.04);color:var(--text-2);cursor:pointer;text-decoration:none;transition:.2s;display:inline-flex;align-items:center;gap:6px;font-family:var(--font)}
.tbtn:hover{border-color:var(--border-glow);color:var(--blue);background:var(--blue-light)}
.container{max-width:1280px;margin:28px auto;padding:0 24px}
.tab-bar{display:flex;gap:2px;margin-bottom:24px;background:var(--surface);border:1px solid var(--border);border-radius:10px;padding:4px}
.tab-btn{flex:1;font-size:11px;font-weight:600;padding:9px 16px;border:none;background:none;cursor:pointer;color:var(--muted);border-radius:7px;transition:.2s;font-family:var(--font);display:flex;align-items:center;justify-content:center;gap:6px}
.tab-btn:hover{color:var(--text-2);background:rgba(255,255,255,.04)}
.tab-btn.active{background:linear-gradient(135deg,rgba(255,45,58,.15),rgba(255,140,66,.08));color:var(--red);border:1px solid rgba(255,45,58,.2)}
.tab-panel{display:none}.tab-panel.active{display:block}
.card{background:var(--surface);border:1px solid var(--border);border-radius:10px;margin-bottom:20px;overflow:hidden}
.card-head{padding:14px 20px;border-bottom:1px solid var(--border);display:flex;justify-content:space-between;align-items:center;background:linear-gradient(180deg,var(--surface-2),var(--surface))}
.card-head h2{font-size:12px;font-weight:700;text-transform:uppercase;letter-spacing:.6px;color:var(--text-2);display:flex;align-items:center;gap:8px}
.card-head h2 span{color:var(--muted);font-weight:400;text-transform:none;letter-spacing:0;font-size:11px}
table{width:100%;border-collapse:collapse}
thead th{padding:10px 14px;text-align:left;font-size:10px;font-weight:700;color:var(--muted);text-transform:uppercase;letter-spacing:.6px;border-bottom:1px solid var(--border);background:var(--bg-3)}
tbody td{padding:11px 14px;border-bottom:1px solid var(--border-light);font-size:12px;vertical-align:middle;color:var(--text-2)}
tbody tr:hover{background:rgba(45,158,255,.03)}
tbody tr:last-child td{border-bottom:none}
.badge{display:inline-flex;align-items:center;padding:3px 8px;border-radius:20px;font-size:10px;font-weight:700;text-transform:uppercase;letter-spacing:.3px;font-family:var(--font-mono)}
.b-master_admin{background:rgba(255,45,58,.12);color:#FF6B6B;border:1px solid rgba(255,45,58,.3)}
.b-dept_admin{background:rgba(45,158,255,.12);color:var(--blue);border:1px solid rgba(45,158,255,.3)}
.b-moderator{background:rgba(255,176,32,.12);color:var(--amber);border:1px solid rgba(255,176,32,.3)}
.b-user{background:rgba(16,223,138,.12);color:var(--green);border:1px solid rgba(16,223,138,.3)}
.status-dot{width:7px;height:7px;border-radius:50%;display:inline-block;margin-right:5px}
.status-active .status-dot{background:var(--green);box-shadow:0 0 6px var(--green)}
.status-inactive .status-dot{background:var(--muted)}
.btn{font-family:var(--font);padding:7px 14px;border:none;border-radius:6px;font-size:11px;font-weight:600;cursor:pointer;transition:.15s;display:inline-flex;align-items:center;gap:5px}
.btn-primary{background:linear-gradient(135deg,var(--red),var(--red-dark));color:#fff;box-shadow:0 2px 8px rgba(255,45,58,.3)}
.btn-primary:hover{box-shadow:0 4px 16px rgba(255,45,58,.4);transform:translateY(-1px)}
.btn-ghost{background:rgba(255,255,255,.04);color:var(--text-2);border:1px solid var(--border)}
.btn-ghost:hover{border-color:var(--border-glow);color:var(--blue)}
.btn-danger{background:rgba(255,45,58,.1);color:#FF6B6B;border:1px solid rgba(255,45,58,.2)}
.btn-danger:hover{background:var(--red);color:#fff}
.btn-warn{background:rgba(255,176,32,.1);color:var(--amber);border:1px solid rgba(255,176,32,.2)}
.btn-success{background:rgba(16,223,138,.1);color:var(--green);border:1px solid rgba(16,223,138,.2)}
.btn-success:hover{background:rgba(16,223,138,.2)}
.btn-sm{padding:4px 10px;font-size:10px}
.form-row{display:flex;gap:12px;flex-wrap:wrap;padding:18px 20px;border-bottom:1px solid var(--border);align-items:flex-end}
.form-row .fg{flex:1;min-width:130px}
.fg label,.mfg label{display:block;font-size:10px;font-weight:700;color:var(--muted);margin-bottom:6px;text-transform:uppercase;letter-spacing:.5px}
.fg input,.fg select,.mfg input,.mfg select{width:100%;padding:9px 12px;border:1.5px solid var(--border);border-radius:6px;font-size:12px;font-family:var(--font);color:var(--text);background:var(--bg-3);outline:none;transition:.2s;-webkit-appearance:none}
.fg input:focus,.fg select:focus,.mfg input:focus,.mfg select:focus{border-color:var(--border-glow);box-shadow:0 0 0 3px rgba(45,158,255,.08)}
.fg select option,.mfg select option{background:var(--bg-2);color:var(--text)}
.search-box{padding:7px 12px 7px 32px;border:1.5px solid var(--border);border-radius:6px;font-size:12px;width:220px;font-family:var(--font);outline:none;background:var(--bg-3);color:var(--text);transition:.2s;background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='14' height='14' viewBox='0 0 24 24' fill='none' stroke='%236B7A9F' stroke-width='2'%3E%3Ccircle cx='11' cy='11' r='8'/%3E%3Cpath d='M21 21l-4.35-4.35'/%3E%3C/svg%3E");background-repeat:no-repeat;background-position:10px center}
.search-box:focus{border-color:var(--border-glow)}
.pw-input-wrap{position:relative}
.pw-input-wrap input{padding-right:36px}
.pw-toggle{position:absolute;right:10px;top:50%;transform:translateY(-50%);background:none;border:none;cursor:pointer;color:var(--muted);font-size:14px;padding:2px;line-height:1}
.msg-ok,.msg-err{padding:12px 16px;border-radius:8px;font-size:12px;margin-bottom:20px;font-weight:500;display:flex;align-items:center;gap:10px}
.msg-ok{background:rgba(16,223,138,.08);border:1px solid rgba(16,223,138,.25);color:var(--green)}
.msg-err{background:rgba(255,45,58,.08);border:1px solid rgba(255,45,58,.25);color:#FF6B6B}
.modal-overlay{display:none;position:fixed;inset:0;background:rgba(0,0,0,.7);z-index:300;align-items:center;justify-content:center;backdrop-filter:blur(4px)}
.modal-overlay.open{display:flex}
.modal{background:var(--surface);border:1px solid var(--border-glow);border-radius:12px;width:520px;max-width:95vw;max-height:90vh;overflow:hidden;box-shadow:0 24px 80px rgba(0,0,0,.7),0 0 0 1px rgba(45,158,255,.1)}
.modal-head{padding:16px 20px;display:flex;justify-content:space-between;align-items:center;background:linear-gradient(135deg,rgba(255,45,58,.12),rgba(255,140,66,.06));border-bottom:1px solid var(--border)}
.modal-head h3{font-size:13px;font-weight:700;color:var(--text);display:flex;align-items:center;gap:8px}
.modal-body{padding:24px 20px;overflow-y:auto;max-height:60vh}
.modal-foot{padding:14px 20px;border-top:1px solid var(--border);display:flex;gap:8px;justify-content:flex-end;background:var(--bg-3)}
.mfg{margin-bottom:16px}
.grid2{display:grid;grid-template-columns:1fr 1fr;gap:14px}
.xbtn{background:none;border:none;cursor:pointer;color:var(--muted);font-size:18px;line-height:1;padding:2px;transition:.2s}
.xbtn:hover{color:var(--text)}
.masters-cats{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:20px}
.masters-cats .cat-btn{font-size:11px;font-weight:600;padding:7px 16px;border-radius:20px;border:1px solid var(--border);background:rgba(255,255,255,.03);color:var(--muted);cursor:pointer;transition:.2s;font-family:var(--font)}
.masters-cats .cat-btn:hover{color:var(--text-2);border-color:var(--border-glow)}
.masters-cats .cat-btn.active{background:var(--blue-light);color:var(--blue);border-color:rgba(45,158,255,.4)}
.masters-empty{text-align:center;padding:40px 20px;color:var(--muted);font-size:12px}
.stat-pills{display:flex;gap:12px;flex-wrap:wrap;margin-bottom:24px}
.stat-pill{background:var(--surface);border:1px solid var(--border);border-radius:10px;padding:14px 18px;flex:1;min-width:130px}
.stat-pill .val{font-size:24px;font-weight:800;font-family:var(--font-mono)}
.stat-pill .lbl{font-size:10px;color:var(--muted);text-transform:uppercase;letter-spacing:.5px;margin-top:3px}
.dept-pill{font-family:var(--font-mono);font-size:10px;font-weight:700;padding:3px 10px;border-radius:20px;background:var(--blue-light);color:var(--blue);border:1px solid rgba(45,158,255,.3)}
.pw-strength{height:3px;border-radius:2px;margin-top:5px;transition:.3s;width:0;background:var(--red)}
@media(max-width:700px){.grid2{grid-template-columns:1fr}.form-row{flex-direction:column}.topbar-logo .sub{display:none}}
</style></head><body>
<div class="topbar">
  <div class="topbar-logo">
    <div class="icon">&#9881;</div>
    <div>
      <div class="name"><em>MPCP</em> Admin Panel</div>
      <div class="sub">USER MANAGEMENT &amp; SYSTEM MASTERS</div>
    </div>
  </div>
  <div class="topbar-actions">
    {% if current_user_role == 'master_admin' %}<span class="badge b-master_admin">Master Admin</span>{% elif current_user_role == 'dept_admin' %}<span class="badge b-dept_admin">Dept Admin &mdash; {{ current_dept_name }}</span>{% endif %}
    <a href="/" class="tbtn">&#8592; Back to App</a>
    <form method="POST" action="/logout" style="display:inline"><input type="hidden" name="csrf_token" value="{{ csrf_token }}">
      <button type="submit" class="tbtn" style="font:inherit;cursor:pointer">Sign Out &#128682;</button></form>
  </div>
</div>
<div class="container">
  {% if msg %}<div class="{{ 'msg-ok' if msg_type=='ok' else 'msg-err' }}"><span>{{ '✓' if msg_type=='ok' else '⚠' }}</span>&nbsp;{{ msg }}</div>{% endif %}
  <div class="tab-bar">
    <button class="tab-btn active" onclick="switchAdminTab('users',this)">&#128100; Users</button>
    <button class="tab-btn" onclick="switchAdminTab('masters',this)">&#9881; Masters</button>
    <button class="tab-btn" onclick="switchAdminTab('audit',this)">&#128203; Audit Log</button>
    <button class="tab-btn" onclick="switchAdminTab('tabperms',this)">&#128274; Tab Permissions</button>
  </div>

  <!-- USERS -->
  <div id="admin-tab-users" class="tab-panel active">
    <div class="stat-pills">
      <div class="stat-pill"><div class="val" style="color:var(--blue)">{{ users|length }}</div><div class="lbl">Total Users</div></div>
      <div class="stat-pill"><div class="val" style="color:var(--green)">{{ users|selectattr('active')|list|length }}</div><div class="lbl">Active</div></div>
      <div class="stat-pill"><div class="val" style="color:var(--violet)">{{ departments|length }}</div><div class="lbl">Departments</div></div>
      <div class="stat-pill"><div class="val" style="color:var(--red)">{{ users|selectattr('role','in',['master_admin','dept_admin'])|list|length }}</div><div class="lbl">Admins</div></div>
    </div>
    <div class="card">
      <div class="card-head"><h2>&#43; Create New User</h2></div>
      <form method="POST" action="/admin/users/create"><input type="hidden" name="csrf_token" value="{{ csrf_token }}">
        <div class="form-row">
          <div class="fg"><label>Full Name *</label><input name="full_name" placeholder="Full name" required autocomplete="off"></div>
          <div class="fg"><label>Username *</label><input name="username" placeholder="username" required autocomplete="off"></div>
          <div class="fg"><label>Password *</label>
            <div class="pw-input-wrap">
              <input name="password" type="password" id="create-pw" placeholder="Min 6 chars" required oninput="checkPwStrength('create-pw','create-pw-str')">
              <button type="button" class="pw-toggle" onclick="togglePw('create-pw',this)">&#128065;</button>
            </div>
            <div class="pw-strength" id="create-pw-str"></div>
          </div>
          <div class="fg"><label>Role *</label>
            <select name="role">
              <option value="user">User</option>
              <option value="moderator">Moderator</option>
              {% if current_user_role in ('master_admin','dept_admin') %}<option value="dept_admin">Dept Admin</option>{% endif %}
              {% if current_user_role == 'master_admin' %}<option value="master_admin">Master Admin</option>{% endif %}
            </select>
          </div>
          <div class="fg"><label>Department</label>
            {% if current_user_role == 'master_admin' %}
            <select name="dept_code"><option value="">&#8212; None (Master) &#8212;</option>{% for d in departments %}<option value="{{ d.code }}">{{ d.name }}</option>{% endfor %}</select>
            {% else %}<input type="text" value="{{ current_dept_name }}" disabled style="opacity:.5"><input type="hidden" name="dept_code" value="{{ current_dept_code }}">{% endif %}
          </div>
          <div class="fg"><label>Emp Code</label><input name="emp_code" placeholder="EMP000XXX"></div>
          <div class="fg" style="min-width:auto;align-self:flex-end"><button class="btn btn-primary" type="submit">&#43; Create</button></div>
        </div>
      </form>
    </div>
    <div class="card">
      <div class="card-head">
        <h2>&#128100; All Users <span>({{ users|length }})</span></h2>
        <div style="display:flex;gap:8px;align-items:center">
          <input class="search-box" placeholder="Filter users..." oninput="filterUsers(this.value)" id="user-search">
          <select id="role-filter" onchange="filterUsers(document.getElementById('user-search').value)" style="padding:7px 10px;border:1.5px solid var(--border);border-radius:6px;font-size:11px;background:var(--bg-3);color:var(--text-2);font-family:var(--font);cursor:pointer;outline:none">
            <option value="">All Roles</option>
            <option value="master_admin">Master Admin</option>
            <option value="dept_admin">Dept Admin</option>
            <option value="moderator">Moderator</option>
            <option value="user">User</option>
          </select>
        </div>
      </div>
      <div style="overflow-x:auto"><table id="users-table">
        <thead><tr>
          <th>Name / Username</th><th>Department</th><th>Role</th><th>Emp Code</th><th>Status</th><th>Locked until</th><th>Reset Password</th><th style="text-align:center">Actions</th>
        </tr></thead>
        <tbody>{% for u in users %}
        <tr data-role="{{ u.role }}" data-name="{{ u.full_name|lower }} {{ u.username|lower }}" data-dept="{{ (u.dept_name or '')|lower }}">
          <td>
            <div style="display:flex;align-items:center;gap:10px">
              <div style="width:30px;height:30px;border-radius:8px;background:linear-gradient(135deg,{% if u.role=='master_admin' %}#FF2D3A,#FF8C42{% elif u.role=='dept_admin' %}#2D9EFF,#1A7FD4{% else %}#8B5CF6,#5B21B6{% endif %});display:flex;align-items:center;justify-content:center;font-weight:800;font-size:12px;color:#fff;flex-shrink:0">{{ u.full_name[0]|upper }}</div>
              <div><div style="font-weight:700;font-size:12px;color:var(--text)">{{ u.full_name }}</div><div style="color:var(--muted);font-size:10px;font-family:'JetBrains Mono',monospace">@{{ u.username }}</div></div>
            </div>
          </td>
          <td>{% if u.dept_name %}<span class="dept-pill">{{ u.dept_name }}</span>{% else %}<span style="color:var(--muted)">&#8212;</span>{% endif %}</td>
          <td><span class="badge b-{{ u.role }}">{{ u.role.replace('_',' ') }}</span></td>
          <td style="font-family:'JetBrains Mono',monospace;font-size:11px;color:var(--muted)">{{ u.emp_code or '&#8212;' }}</td>
          <td><span class="status-{{ 'active' if u.active else 'inactive' }}" style="display:flex;align-items:center;font-size:11px;font-weight:600;color:{{ '#10DF8A' if u.active else '#6B7A9F' }}"><span class="status-dot"></span>{{ 'Active' if u.active else 'Inactive' }}</span></td>
          <td style="font-size:11px">{% if u.locked_until and u.locked_until > now_iso %}<span style="color:var(--red);font-weight:600">{{ u.locked_until.replace('T',' ') }}</span>
            <form method="POST" action="/admin/users/{{ u.id }}/clear_lock" style="display:inline" onsubmit="return confirm('Clear the login lock for @{{ u.username }}?')"><input type="hidden" name="csrf_token" value="{{ csrf_token }}"><button class="btn btn-ghost btn-sm" type="submit">Clear lock</button></form>
            {% else %}<span style="color:var(--muted)">&#8212;</span>{% endif %}</td>
          <td>
            <form method="POST" action="/admin/users/{{ u.id }}/reset" style="display:flex;gap:6px;align-items:center"><input type="hidden" name="csrf_token" value="{{ csrf_token }}">
              <div class="pw-input-wrap"><input name="new_password" type="password" placeholder="New password" style="padding:6px 32px 6px 10px;border:1.5px solid var(--border);border-radius:6px;font-size:11px;width:130px;background:var(--bg-3);color:var(--text);outline:none;transition:.2s" onfocus="this.style.borderColor='var(--border-glow)'" onblur="this.style.borderColor='var(--border)'"><button type="button" class="pw-toggle" onclick="togglePwEl(this.previousElementSibling,this)">&#128065;</button></div>
              <button class="btn btn-warn btn-sm" type="submit">Reset</button>
            </form>
          </td>
          <td>
            <div style="display:flex;gap:5px;justify-content:center;flex-wrap:wrap">
              <button class="btn btn-ghost btn-sm" onclick="openEdit('{{ u.id }}','{{ u.username }}','{{ u.full_name }}','{{ u.role }}','{{ u.dept_code or '' }}','{{ u.emp_code or '' }}')">&#9998; Edit</button>
              <form method="POST" action="/admin/users/{{ u.id }}/toggle" style="display:inline"><input type="hidden" name="csrf_token" value="{{ csrf_token }}"><button class="btn btn-sm {{ 'btn-danger' if u.active else 'btn-success' }}" type="submit">{{ 'Disable' if u.active else 'Enable' }}</button></form>
              {% if current_user_role == 'master_admin' and u.username != 'admin' %}<button class="btn btn-danger btn-sm" onclick="confirmDelete('{{ u.id }}','{{ u.username }}')">&#128465;</button>{% endif %}
            </div>
          </td>
        </tr>{% endfor %}</tbody>
      </table></div>
    </div>
  </div>

  <!-- MASTERS -->
  <div id="admin-tab-masters" class="tab-panel">
    <div class="card">
      <div class="card-head"><h2>&#9881; System Masters <span>Manage all dropdown values used across the app</span></h2><button class="btn btn-primary btn-sm" onclick="openAddMaster()">&#43; Add Item</button></div>
      <div style="padding:18px 20px">
        <div class="masters-cats">
          <button class="cat-btn active" onclick="loadMasters('frequency',this)">&#9200; Frequencies</button>
          <button class="cat-btn" onclick="loadMasters('unit',this)">&#128207; Units / UoM</button>
          <button class="cat-btn" onclick="loadMasters('emp_level',this)">&#127970; Employee Levels</button>
          <button class="cat-btn" onclick="loadMasters('cp_source',this)">&#128203; CP Sources</button>
          <button class="cat-btn" onclick="loadMasters('location_type',this)">&#128205; Location Types</button>
        </div>
        <div id="masters-content"><p class="masters-empty">&#9881;<br>Select a category above.</p></div>
      </div>
    </div>
  </div>

  <!-- AUDIT -->
  <div id="admin-tab-audit" class="tab-panel">
    <div class="card">
      <div class="card-head">
        <h2>&#128203; Audit Log</h2>
        <div style="display:flex;gap:8px;align-items:center">
          <input class="search-box" placeholder="Filter activity..." oninput="filterAudit(this.value)">
          <button class="btn btn-ghost btn-sm" onclick="loadAudit()">&#8635; Refresh</button>
        </div>
      </div>
      <div style="overflow-x:auto"><table id="audit-table">
        <thead><tr><th style="width:130px">Time</th><th style="width:36px"></th><th>Activity</th><th style="text-align:right">IP</th></tr></thead>
        <tbody id="audit-tbody"><tr><td colspan="4" style="text-align:center;padding:30px;color:var(--muted)">Click Refresh to load audit records</td></tr></tbody>
      </table></div>
    </div>
  </div>

  <!-- TAB PERMISSIONS -->
  <div id="admin-tab-tabperms" class="tab-panel">
    <div style="max-width:960px;margin:0 auto;padding:24px 0">
      <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:18px">
        <div>
          <h2 style="font-size:18px;font-weight:800;margin:0">&#128274; Tab Permissions</h2>
          <p style="font-size:12px;color:#888;margin:4px 0 0">Control which tabs each role can see, write to, or delete from. Changes apply on next page load.</p>
        </div>
        <button onclick="saveTabPerms()" style="padding:9px 22px;border-radius:8px;background:#ED1C24;color:#fff;border:none;cursor:pointer;font-weight:700;font-size:13px">&#128190; Save Changes</button>
      </div>
      <div id="tab-perms-container" style="background:#fff;border-radius:12px;box-shadow:0 1px 8px rgba(0,0,0,.10);overflow:auto">
        <div style="padding:24px;color:#aaa;font-style:italic">Loading permission matrix…</div>
      </div>
      <p style="font-size:11px;color:#aaa;margin-top:10px">&#9432; master_admin always has full access and cannot be restricted.</p>
    </div>
  </div>
  <!-- end tabperms -->

</div>

<!-- EDIT MODAL -->
<div class="modal-overlay" id="edit-modal">
  <div class="modal">
    <div class="modal-head"><h3>&#9998; Edit User</h3><button class="xbtn" onclick="closeEdit()">&#10005;</button></div>
    <form method="POST" id="edit-form"><input type="hidden" name="csrf_token" value="{{ csrf_token }}">
      <div class="modal-body">
        <div class="grid2">
          <div class="mfg"><label>Full Name *</label><input name="name" id="e-name" required autocomplete="off"></div>
          <div class="mfg"><label>Username</label><input name="username" id="e-username" style="opacity:.5;cursor:not-allowed" readonly></div>
        </div>
        <div class="grid2">
          <div class="mfg"><label>Role *</label><select name="role" id="e-role"><option value="user">User</option><option value="moderator">Moderator</option>{% if current_user_role in ('master_admin','dept_admin') %}<option value="dept_admin">Dept Admin</option>{% endif %}{% if current_user_role == 'master_admin' %}<option value="master_admin">Master Admin</option>{% endif %}</select></div>
          <div class="mfg"><label>Department</label>{% if current_user_role == 'master_admin' %}<select name="dept_code" id="e-dept"><option value="">&#8212; None (Master) &#8212;</option>{% for d in departments %}<option value="{{ d.code }}">{{ d.name }}</option>{% endfor %}</select>{% else %}<input type="text" value="{{ current_dept_name }}" disabled style="opacity:.5"><input type="hidden" name="dept_code" value="{{ current_dept_code }}">{% endif %}</div>
        </div>
        <div class="mfg"><label>Emp Code</label><input name="emp_code" id="e-emp" placeholder="EMP000XXX"></div>
      </div>
      <div class="modal-foot"><button type="button" class="btn btn-ghost" onclick="closeEdit()">Cancel</button><button type="submit" class="btn btn-primary">Save Changes</button></div>
    </form>
  </div>
</div>

<!-- MASTERS MODAL -->
<div class="modal-overlay" id="master-modal">
  <div class="modal">
    <div class="modal-head"><h3 id="master-modal-title">&#43; Add Master Item</h3><button class="xbtn" onclick="closeMasterModal()">&#10005;</button></div>
    <div class="modal-body">
      <input type="hidden" id="master-id">
      <div class="mfg"><label>Category *</label><select id="master-cat"><option value="frequency">Frequencies</option><option value="unit">Units / UoM</option><option value="emp_level">Employee Levels</option><option value="cp_source">CP Sources</option><option value="location_type">Location Types</option></select></div>
      <div class="mfg"><label>Value * <span style="font-size:10px;color:var(--muted);font-weight:400">(stored internally, e.g. "Weekly")</span></label><input type="text" id="master-value" placeholder="e.g. Weekly" autocomplete="off"></div>
      <div class="mfg"><label>Display Label <span style="font-size:10px;color:var(--muted);font-weight:400">(shown in dropdowns — defaults to value)</span></label><input type="text" id="master-label" placeholder="e.g. Every Week"></div>
      <div class="mfg"><label>Sort Order</label><input type="number" id="master-sort" value="0" min="0"></div>
    </div>
    <div class="modal-foot"><button class="btn btn-ghost" onclick="closeMasterModal()">Cancel</button><button class="btn btn-primary" onclick="saveMaster()">Save</button></div>
  </div>
</div>

<!-- DELETE CONFIRM -->
<div class="modal-overlay" id="del-modal">
  <div class="modal" style="width:380px">
    <div class="modal-head" style="background:rgba(255,45,58,.12)"><h3>&#128465; Confirm Delete</h3><button class="xbtn" onclick="closeDelModal()">&#10005;</button></div>
    <div class="modal-body">
      <p style="font-size:13px;color:var(--text-2);margin-bottom:8px">Delete user <strong id="del-username" style="color:var(--red)"></strong>?</p>
      <p style="font-size:11px;color:var(--muted)">This cannot be undone. All assignments linked to this user will be removed.</p>
    </div>
    <div class="modal-foot"><button class="btn btn-ghost" onclick="closeDelModal()">Cancel</button><form method="POST" id="del-form" style="display:inline"><input type="hidden" name="csrf_token" value="{{ csrf_token }}"><button class="btn" type="submit" style="background:var(--red);color:#fff;font-weight:700">Delete</button></form></div>
  </div>
</div>

<script>
const CSRF_TOKEN='{{ csrf_token }}';
function apiFetch(url,opts){opts=opts||{};opts.credentials='same-origin';opts.headers=Object.assign({},opts.headers||{},{'X-CSRF-Token':CSRF_TOKEN,'X-Requested-With':'XMLHttpRequest'});return fetch(url,opts)}

function esc(s){return String(s||'').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;')}
function togglePw(id,btn){var el=document.getElementById(id);el.type=el.type==='password'?'text':'password';btn.textContent=el.type==='password'?'👁':'🙈'}
function togglePwEl(el,btn){el.type=el.type==='password'?'text':'password';btn.textContent=el.type==='password'?'👁':'🙈'}
function checkPwStrength(id,barId){
  var pw=document.getElementById(id)?.value||'';var bar=document.getElementById(barId);if(!bar)return;
  var s=0;if(pw.length>=6)s++;if(pw.length>=10)s++;if(/[A-Z]/.test(pw))s++;if(/[0-9]/.test(pw))s++;if(/[^A-Za-z0-9]/.test(pw))s++;
  bar.style.width=(Math.min(s/4,1)*100)+'%';bar.style.background=s<=1?'var(--red)':s<=3?'var(--amber)':'var(--green)';
}
function switchAdminTab(name,btn){
  document.querySelectorAll('.tab-panel').forEach(function(p){p.classList.remove('active')});
  document.querySelectorAll('.tab-btn').forEach(function(b){b.classList.remove('active')});
  document.getElementById('admin-tab-'+name).classList.add('active');btn.classList.add('active');
  if(name==='audit')loadAudit();
  if(name==='masters')loadMasters(_mastersCat,document.querySelector('.cat-btn.active'));
  if(name==='tabperms')loadTabPerms();
}

// ── TAB PERMISSIONS MATRIX ────────────────────────────────────────────────
var _tabPermsData = []
var TAB_META = [
  {id:'dashboard', label:'Dashboard',        icon:'&#128202;'},
  {id:'team',      label:'Team',             icon:'&#128101;'},
  {id:'master',    label:'Master Setup',     icon:'&#128295;'},
  {id:'data',      label:'Data Manager',     icon:'&#128193;'},
  {id:'entry',     label:'Quick Entry',      icon:'&#9889;'},
  {id:'reports',   label:'Reports',          icon:'&#128200;'},
  {id:'mpcp',      label:'MPCP Management',  icon:'&#127919;'},
  {id:'org',       label:'Org Tree',         icon:'&#127970;'},
]
var ROLE_META = [
  {id:'master_admin', label:'Master Admin', color:'#7c3aed', locked:true},
  {id:'dept_admin',   label:'Dept Admin',   color:'#1d4ed8', locked:false},
  {id:'moderator',    label:'Moderator',    color:'#0369a1', locked:false},
  {id:'user',         label:'User',         color:'#374151', locked:false},
]

function loadTabPerms(){
  var container = document.getElementById('tab-perms-container')
  if(!container) return
  container.innerHTML = '<div style="padding:24px;color:#aaa;font-style:italic">Loading…</div>'
  apiFetch('/api/tab_permissions')
    .then(function(r){ return r.json() })
    .then(function(rows){
      if(!Array.isArray(rows)){
        container.innerHTML = '<div style="padding:24px;color:red">Error loading permissions: '+(rows.error||'unexpected response')+'</div>'
        return
      }
      _tabPermsData = rows
      // If empty (first boot race), seed with defaults and retry once
      if(!rows.length){
        container.innerHTML = '<div style="padding:24px;color:#aaa;font-style:italic">Seeding defaults…</div>'
        setTimeout(function(){ loadTabPerms() }, 1200)
        return
      }
      renderTabPermsMatrix(rows)
    })
    .catch(function(e){ container.innerHTML = '<div style="padding:24px;color:red">Network error: '+e.message+'</div>' })
}

function renderTabPermsMatrix(rows){
  var container = document.getElementById('tab-perms-container')
  if(!container) return
  // Build lookup: role+tab -> {visible,can_write,can_delete}
  var lookup = {}
  rows.forEach(function(r){ lookup[r.role+':'+r.tab] = r })

  var html = '<table style="width:100%;border-collapse:collapse;font-size:12px">'
  // Header row: role columns
  html += '<thead><tr>'
  html += '<th style="padding:12px 16px;text-align:left;background:#f8f8f8;border-bottom:2px solid #eee;width:140px;font-size:11px;color:#555;font-weight:700;text-transform:uppercase;letter-spacing:.5px">TAB</th>'
  ROLE_META.forEach(function(role){
    html += '<th style="padding:12px 8px;text-align:center;background:#f8f8f8;border-bottom:2px solid #eee;min-width:160px">'
    html += '<span style="display:inline-block;padding:3px 10px;border-radius:20px;background:'+role.color+';color:#fff;font-size:10px;font-weight:700">'+role.label+'</span>'
    if(role.locked) html += '<div style="font-size:9px;color:#aaa;margin-top:3px">always full access</div>'
    html += '</th>'
  })
  html += '</tr></thead><tbody>'

  // One row per tab
  TAB_META.forEach(function(tab, ti){
    var bg = ti%2===0 ? '#fff' : '#fafafa'
    html += '<tr style="background:'+bg+'">'
    html += '<td style="padding:10px 16px;border-bottom:1px solid #f0f0f0;font-weight:700;font-size:12px">'
    html += tab.icon+' '+tab.label+'</td>'

    ROLE_META.forEach(function(role){
      var key = role.id+':'+tab.id
      var p = lookup[key] || {visible:1,can_write:1,can_delete:0}
      html += '<td style="padding:10px 8px;border-bottom:1px solid #f0f0f0;text-align:center">'
      if(role.locked){
        html += '<span style="color:#aaa;font-size:11px">&#128274; locked</span>'
      } else {
        html += '<div style="display:flex;flex-direction:column;gap:5px;align-items:center">'
        // Visible toggle
        html += '<label style="display:flex;align-items:center;gap:5px;font-size:11px;cursor:pointer">'
        html += '<input type="checkbox" data-role="'+role.id+'" data-tab="'+tab.id+'" data-field="visible" '+(p.visible?'checked':'')+' onchange="onPermChange(this)">'
        html += '<span style="color:#374151">Visible</span></label>'
        // Write toggle
        html += '<label style="display:flex;align-items:center;gap:5px;font-size:11px;cursor:pointer" id="wlabel-'+role.id+'-'+tab.id+'">'
        html += '<input type="checkbox" data-role="'+role.id+'" data-tab="'+tab.id+'" data-field="can_write" '+(p.can_write&&p.visible?'checked':'')+' '+(p.visible?'':'disabled')+' onchange="onPermChange(this)">'
        html += '<span style="color:#374151">Write</span></label>'
        // Delete toggle
        html += '<label style="display:flex;align-items:center;gap:5px;font-size:11px;cursor:pointer" id="dlabel-'+role.id+'-'+tab.id+'">'
        html += '<input type="checkbox" data-role="'+role.id+'" data-tab="'+tab.id+'" data-field="can_delete" '+(p.can_delete&&p.visible?'checked':'')+' '+(p.visible?'':'disabled')+' onchange="onPermChange(this)">'
        html += '<span style="color:#374151">Delete</span></label>'
        html += '</div>'
      }
      html += '</td>'
    })
    html += '</tr>'
  })

  html += '</tbody></table>'
  container.innerHTML = html
}

function onPermChange(el){
  var role=el.dataset.role, tab=el.dataset.tab, field=el.dataset.field
  // If Visible is unchecked, disable and uncheck Write + Delete
  if(field==='visible'){
    var on=el.checked
    ;['can_write','can_delete'].forEach(function(f){
      var cb = document.querySelector('[data-role="'+role+'"][data-tab="'+tab+'"][data-field="'+f+'"]')
      if(cb){ cb.disabled=!on; if(!on) cb.checked=false }
    })
  }
}

function saveTabPerms(){
  var payload = []
  TAB_META.forEach(function(tab){
    ROLE_META.forEach(function(role){
      if(role.locked) return
      var get = function(field){
        var cb = document.querySelector('[data-role="'+role.id+'"][data-tab="'+tab.id+'"][data-field="'+field+'"]')
        return cb ? (cb.checked?1:0) : 1
      }
      payload.push({role:role.id, tab:tab.id, visible:get('visible'), can_write:get('can_write'), can_delete:get('can_delete')})
    })
  })
  apiFetch('/api/tab_permissions',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)})
    .then(function(r){return r.json()})
    .then(function(res){
      if(res.ok) alert('Tab permissions saved. Changes apply on next login.')
      else alert('Save failed: '+(res.error||'unknown error'))
    })
    .catch(function(){ alert('Network error saving permissions') })
}
function filterUsers(q){
  var rf=document.getElementById('role-filter')?.value||'';q=(q||'').toLowerCase();
  document.querySelectorAll('#users-table tbody tr').forEach(function(r){
    r.style.display=((!q||(r.dataset.name||'').includes(q)||(r.dataset.dept||'').includes(q))&&(!rf||r.dataset.role===rf))?'':'none';
  });
}
function openEdit(id,username,name,role,dept,emp){
  document.getElementById('edit-form').action='/admin/users/'+id+'/edit';
  document.getElementById('e-name').value=name;document.getElementById('e-username').value=username;
  document.getElementById('e-role').value=role;var de=document.getElementById('e-dept');if(de)de.value=dept;
  document.getElementById('e-emp').value=emp;document.getElementById('edit-modal').classList.add('open');
  document.getElementById('e-name').focus();
}
function closeEdit(){document.getElementById('edit-modal').classList.remove('open')}
function confirmDelete(id,username){
  document.getElementById('del-username').textContent='@'+username;
  document.getElementById('del-form').action='/admin/users/'+id+'/delete';
  document.getElementById('del-modal').classList.add('open');
}
function closeDelModal(){document.getElementById('del-modal').classList.remove('open')}
var _mastersCat='frequency';
var catLabels={frequency:'Frequencies',unit:'Units / UoM',emp_level:'Employee Levels',cp_source:'CP Sources',location_type:'Location Types'};
var catIcons={frequency:'⏰',unit:'📐',emp_level:'🏗',cp_source:'📋',location_type:'📍'};
function loadMasters(cat,btn){
  _mastersCat=cat;
  document.querySelectorAll('.cat-btn').forEach(function(b){b.classList.remove('active')});
  if(btn)btn.classList.add('active');
  document.getElementById('master-cat').value=cat;
  var el=document.getElementById('masters-content');
  el.innerHTML='<div style="text-align:center;padding:32px;color:var(--muted);font-size:12px">Loading...</div>';
  apiFetch('/api/masters/'+cat,{credentials:'include'}).then(function(r){return r.json()}).then(function(rows){
    var html='<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:14px">'
      +'<div style="font-size:12px;font-weight:600;color:var(--text-2)">'+(catIcons[cat]||'')+' '+catLabels[cat]
      +'<span style="color:var(--muted);font-weight:400;margin-left:8px">('+rows.length+' items)</span></div>'
      +'<button class="btn btn-primary btn-sm" onclick="openAddMaster()">&#43; Add Item</button></div>';
    if(!rows.length){
      html+='<div class="masters-empty" style="border:1px dashed var(--border);border-radius:8px;padding:32px">'
        +'<div style="font-size:28px;margin-bottom:8px">'+(catIcons[cat]||'⚙')+'</div>'
        +'No items yet. Add one to populate this dropdown in the app.</div>';
    } else {
      html+='<table><thead><tr><th>Value</th><th>Display Label</th><th>Sort</th><th>Actions</th></tr></thead><tbody>';
      rows.forEach(function(r){
        html+='<tr>'
          +'<td><code style="font-family:var(--font-mono);font-size:11px;color:var(--blue);background:var(--blue-light);padding:2px 8px;border-radius:4px">'+esc(r.value)+'</code></td>'
          +'<td style="color:var(--text)">'+esc(r.label||r.value)+'</td>'
          +'<td style="color:var(--muted);font-size:11px;font-family:var(--font-mono)">'+r.sort_order+'</td>'
          +'<td><div style="display:flex;gap:6px">'
          +'<button class="btn btn-ghost btn-sm" data-mid="'+esc(r.id)+'" data-mval="'+esc(r.value)+'" data-mlbl="'+esc(r.label||r.value)+'" data-msort="'+r.sort_order+'" onclick="openEditMasterFromBtn(this)">&#9998; Edit</button>'
          +'<button class="btn btn-danger btn-sm" data-mid="'+esc(r.id)+'" data-mval="'+esc(r.value)+'" onclick="deleteMasterFromBtn(this)">&#128465;</button>'
          +'</div></td></tr>';
      });
      html+='</tbody></table>';
    }
    el.innerHTML=html;
  }).catch(function(e){el.innerHTML='<p style="color:var(--red);padding:12px;font-size:12px">Error: '+esc(e.message)+'</p>'});
}
function openAddMaster(){
  document.getElementById('master-modal-title').textContent='+ Add Master Item';
  document.getElementById('master-id').value='';document.getElementById('master-cat').value=_mastersCat;
  document.getElementById('master-value').value='';document.getElementById('master-label').value='';
  document.getElementById('master-sort').value='0';document.getElementById('master-modal').classList.add('open');
  document.getElementById('master-value').focus();
}
function openEditMasterFromBtn(b){openEditMaster({id:b.dataset.mid,value:b.dataset.mval,label:b.dataset.mlbl,sort_order:b.dataset.msort})}
function deleteMasterFromBtn(b){deleteMaster(b.dataset.mid,b.dataset.mval)}
function openEditMaster(r){
  document.getElementById('master-modal-title').textContent='✏ Edit Item';
  document.getElementById('master-id').value=r.id;document.getElementById('master-cat').value=_mastersCat;
  document.getElementById('master-value').value=r.value;document.getElementById('master-label').value=r.label||r.value;
  document.getElementById('master-sort').value=r.sort_order||0;document.getElementById('master-modal').classList.add('open');
  document.getElementById('master-value').focus();
}
function closeMasterModal(){document.getElementById('master-modal').classList.remove('open')}
function saveMaster(){
  var mid=document.getElementById('master-id').value;var cat=document.getElementById('master-cat').value;
  var val=document.getElementById('master-value').value.trim();var lbl=document.getElementById('master-label').value.trim();
  var srt=parseInt(document.getElementById('master-sort').value)||0;
  if(!val){alert('Value is required');return}
  var url=mid?'/api/masters/'+mid:'/api/masters';var method=mid?'PUT':'POST';
  var body=mid?{value:val,label:lbl,sort_order:srt}:{category:cat,value:val,label:lbl,sort_order:srt};
  apiFetch(url,{method:method,credentials:'include',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)})
    .then(function(r){return r.json()}).then(function(d){
      if(d.ok||d.id){closeMasterModal();loadMasters(_mastersCat,null)}else alert(d.error||'Error saving');
    }).catch(function(e){alert('Error: '+e.message)});
}
function deleteMaster(id,val){
  if(!confirm('Delete "'+val+'"? This cannot be undone.'))return;
  apiFetch('/api/masters/'+id,{method:'DELETE',credentials:'include'}).then(function(r){return r.json()}).then(function(d){
    if(d.ok)loadMasters(_mastersCat,null);else alert(d.error||'Error');
  });
}
function filterAudit(q){
  q=q.toLowerCase();document.querySelectorAll('#audit-table tbody tr').forEach(function(r){r.style.display=r.textContent.toLowerCase().includes(q)?'':'none'});
}
function loadAudit(){
  var tb=document.getElementById('audit-tbody');
  tb.innerHTML="<tr><td colspan='4' style='text-align:center;padding:28px;color:var(--muted)'>Loading...</td></tr>";
  apiFetch('/api/audit_log').then(function(r){return r.json()}).then(function(rows){
    if(!rows.length){tb.innerHTML="<tr><td colspan='4' style='text-align:center;padding:28px;color:var(--muted)'>No audit records yet.</td></tr>";return}
    var icons={LOGIN:'🔑',LOGOUT:'🚪',USER_CREATE:'👤',USER_EDIT:'✏️',USER_ENABLE:'✅',USER_DISABLE:'🚫',PASSWORD_RESET:'🗝️',PASSWORD_CHANGE:'🔒',EMP_CREATE:'👷',EMP_UPDATE:'✏️',EMP_DELETE:'🗑️',MP_SAVE:'📋',MP_DELETE:'🗑️',CP_SAVE:'📌',CP_DELETE:'🗑️',PERF_IMPORT:'📊',DEPT_CREATE:'🏢',LOC_SAVE:'📍',MPCP_PUBLISH:'🚀',MPCP_STATUS:'🔄',MASTER_CREATE:'⚙️',MASTER_UPDATE:'✏️'};
    var bgMap={LOGIN:'rgba(45,158,255,.04)',USER_CREATE:'rgba(16,223,138,.04)',USER_DISABLE:'rgba(255,45,58,.04)',USER_ENABLE:'rgba(16,223,138,.04)',PASSWORD_RESET:'rgba(255,176,32,.04)',EMP_DELETE:'rgba(255,45,58,.04)',MPCP_PUBLISH:'rgba(139,92,246,.04)'};
    var tcMap={LOGIN:'var(--blue)',USER_CREATE:'var(--green)',USER_DISABLE:'var(--red)',USER_ENABLE:'var(--green)',USER_EDIT:'var(--amber)',PASSWORD_RESET:'var(--amber)',EMP_CREATE:'var(--green)',EMP_DELETE:'var(--red)',MP_SAVE:'var(--green)',MP_DELETE:'var(--red)',CP_SAVE:'var(--green)',CP_DELETE:'var(--red)',PERF_IMPORT:'var(--violet)',MPCP_PUBLISH:'var(--violet)',MASTER_CREATE:'var(--blue)',MASTER_UPDATE:'var(--amber)'};
    function desc(r){
      var a=r.action,who=r.actor_name||'System',d=r.detail||'';
      var m={LOGIN:who+' signed in'+(d.includes('master_admin')?' as Master Admin':d.includes('dept_admin')?' as Dept Admin':''),
        LOGOUT:who+' signed out',PASSWORD_CHANGE:'Password changed by '+who,PASSWORD_RESET:who+' reset a password',
        USER_CREATE:who+' created user: '+d.replace('Admin created:','').replace('API created:','').trim().split(' ')[0],
        USER_ENABLE:who+' enabled a user account',USER_DISABLE:who+' disabled a user account',USER_EDIT:who+' edited a user profile',
        EMP_CREATE:who+' added an employee record',EMP_UPDATE:who+' updated an employee',EMP_DELETE:who+' deleted an employee',
        MP_SAVE:who+' saved a Managing Point',MP_DELETE:who+' deleted an MP',CP_SAVE:who+' saved a Checking Point',CP_DELETE:who+' deleted a CP',
        PERF_IMPORT:who+' imported '+d.split(' ')[0]+' perf records',DEPT_CREATE:who+' created a department',LOC_SAVE:who+' saved a location',
        MPCP_PUBLISH:who+' published MPCP: '+d,MPCP_STATUS:who+' changed MPCP status',MASTER_CREATE:who+' added master: '+d,MASTER_UPDATE:who+' updated master: '+d};
      return m[a]||who+': '+a.replace(/_/g,' ').toLowerCase();
    }
    tb.innerHTML=rows.map(function(r){
      var ts=(r.ts||'').replace('T',' ').slice(0,16);
      return '<tr style="background:'+(bgMap[r.action]||'transparent')+';border-bottom:1px solid var(--border-light)">'
        +'<td style="padding:10px 14px;color:var(--muted);font-family:var(--font-mono);font-size:10px;white-space:nowrap">'+esc(ts)+'</td>'
        +'<td style="padding:10px 8px;text-align:center;font-size:14px">'+(icons[r.action]||'📝')+'</td>'
        +'<td style="padding:10px 14px;font-size:12px;font-weight:600;color:'+(tcMap[r.action]||'var(--text-2)')+'">'+esc(desc(r))+'</td>'
        +'<td style="padding:10px 14px;text-align:right;color:var(--muted);font-size:10px;font-family:var(--font-mono)">'+esc(r.ip||'')+'</td></tr>';
    }).join('');
  }).catch(function(e){tb.innerHTML="<tr><td colspan='4' style='color:var(--red);padding:12px'>Error: "+esc(e.message)+"</td></tr>"});
}
['edit-modal','master-modal','del-modal'].forEach(function(id){
  var el=document.getElementById(id);if(el)el.addEventListener('click',function(e){if(e.target===this)this.classList.remove('open')});
});
document.addEventListener('keydown',function(e){if(e.key==='Escape'){closeEdit();closeMasterModal();closeDelModal()}});
// Pre-load tab permissions so matrix is ready when user clicks the tab
loadTabPerms();
</script></body></html>"""

def admin_users_data(db, current_role, current_dept):
    if current_role == 'master_admin':
        users = R(db.execute(
            "SELECT u.*,d.name dept_name FROM users u LEFT JOIN departments d ON d.code=u.dept_code ORDER BY u.dept_code,u.full_name"
        ).fetchall())
    else:
        users = R(db.execute(
            "SELECT u.*,d.name dept_name FROM users u LEFT JOIN departments d ON d.code=u.dept_code WHERE u.dept_code=? ORDER BY u.full_name",
            (current_dept,)
        ).fetchall())
    depts = R(db.execute("SELECT code,name FROM departments WHERE active=1 ORDER BY name").fetchall())
    return users, depts


@app.route('/api/change_password', methods=['POST'])
def change_password():
    u = current_user()
    d = request.json or {}
    cur = d.get('current','')
    new_pw = d.get('new_password','')
    if not cur or not new_pw:
        return json_error('All fields required')
    rule = password_problem(new_pw, u.get('username'))
    if rule: raise ApiError('bad_request', rule)
    db = get_master_conn()
    user = db.execute("SELECT * FROM users WHERE id=?", (u['id'],)).fetchone()
    if not user or not verify_password(cur, user['password_hash']):
        raise ApiError('forbidden_capability', 'Current password is incorrect', 403)
    _set_password(u['id'], new_pw)
    log_audit('PASSWORD_CHANGE', 'user', u['id'], 'Self-service password change')
    fresh = dict(u); fresh['must_change'] = False; session['mpcp_user'] = fresh
    return jsonify({'ok': True})

#: the audit filters a screen offers, and the column each one reads. Free text is
#: handled separately because it spans several columns.
_AUDIT_FILTERS = {'action': 'action', 'entity': 'entity', 'target_id': 'target_id',
                  'dept': 'dept_code', 'actor': 'actor_name'}


@app.route('/api/audit_log')
def get_audit_log():
    """The audit trail, filtered and paged (TODOS: deferred here from Phase 1).

    Phase 3 turned this from something only written into something read: under
    OD-W3 (b) an approval moves no figure, so the record that a named person
    looked at a failure *is* the deliverable, and a trail nobody can read is not
    one. Paging is by id rather than by offset, because rows arrive while a
    person is reading and an offset would show them the same row twice.

    Still `audit.view`, which only a master_admin holds. Whether a department
    head should read their own department's trail is a real question and is
    raised in TODOS.md rather than answered by widening a capability here.
    """
    db = get_master_conn()
    limit = min(max(int(_num(request.args.get('limit'), 100) or 100), 1), 500)
    wh, params = ['1=1'], []
    for arg, col in _AUDIT_FILTERS.items():
        v = (request.args.get(arg) or '').strip()
        if v:
            # action and entity are matched as prefixes, so WF_ finds every
            # transition without the caller having to know their names
            wh.append(f'{col} LIKE ?')
            params.append(v + '%' if arg in ('action', 'entity') else v)
    q = (request.args.get('q') or '').strip()
    if q:
        wh.append('(detail LIKE ? OR target_id LIKE ? OR actor_name LIKE ? OR reason LIKE ?)')
        params += [f'%{q}%'] * 4
    # ts is 'YYYY-MM-DD HH:MM:SS' in UTC, so a date compares as a string once the
    # upper bound is given the end of its day
    for arg, op, tail in (('from', '>=', ''), ('to', '<=', ' 23:59:59')):
        v = (request.args.get(arg) or '').strip()
        if v:
            wh.append(f'ts {op} ?')
            params.append(v[:10] + tail)
    before = (request.args.get('before_id') or '').strip()
    if before.isdigit():
        wh.append('id < ?')
        params.append(int(before))
    rows = db.execute('SELECT * FROM audit_log WHERE ' + ' AND '.join(wh) +
                      ' ORDER BY id DESC LIMIT ?', params + [limit + 1]).fetchall()
    more = len(rows) > limit
    rows = rows[:limit]
    return jsonify({'rows': [dict(r) for r in rows],
                    'next_before_id': rows[-1]['id'] if (more and rows) else None,
                    'actions': [r[0] for r in db.execute(
                        'SELECT DISTINCT action FROM audit_log ORDER BY action')]})


@app.context_processor
def _template_ctx():
    return {'csrf_token': session.get('csrf', ''), 'now_iso': datetime.datetime.now().isoformat(timespec='seconds')}


def _render_admin(msg=None, msg_type=None):
    u = current_user()
    db = get_master_conn()
    users, depts = admin_users_data(db, u['role'], u.get('dept_code'))
    return render_template_string(ADMIN_HTML, users=users, departments=depts,
        current_user_role=u['role'],
        current_dept_code=u.get('dept_code',''),
        current_dept_name=next((d['name'] for d in depts if d['code']==u.get('dept_code')), 'All Departments'),
        msg=msg, msg_type=msg_type)


@app.route('/admin')
@app.route('/admin/users')
def admin_panel():
    return _render_admin()

@app.route('/admin/users/create', methods=['POST'])
def admin_create_user():
    f = request.form
    try:
        create_user(current_user(), {'username': f.get('username'), 'full_name': f.get('full_name'),
                                     'password': f.get('password', ''), 'role': f.get('role', 'user'),
                                     'dept_code': f.get('dept_code', ''), 'emp_code': f.get('emp_code', '')})
    except ApiError as e:
        return _admin_msg(e.detail, 'err')
    return _admin_msg(f"User @{f.get('username','').strip().lower()} created; they must change the password at first sign-in", 'ok')

@app.route('/admin/users/<uid2>/delete', methods=['POST'])
def admin_delete_user(uid2):
    u = current_user()
    if u['id'] == uid2:
        return jsonify({'ok': False, 'error': 'Cannot delete your own account'})
    db = get_master_conn()
    user = db.execute('SELECT * FROM users WHERE id=?', (uid2,)).fetchone()
    if not user:
        return jsonify({'ok': False, 'error': 'User not found'})
    if user['role'] == 'master_admin' and db.execute(
            "SELECT COUNT(*) FROM users WHERE role='master_admin' AND active=1 AND id<>?", (uid2,)).fetchone()[0] == 0:
        return jsonify({'ok': False, 'error': 'Cannot delete the last active master admin'})
    db.execute('DELETE FROM users WHERE id=?', (uid2,))
    db.commit()
    log_audit('USER_DELETE', 'user', uid2, f'Admin deleted user {user["username"]}', old=dict(user) | {'password_hash': '***'})
    return jsonify({'ok': True, 'msg': f'User {user["username"]} deleted'})

@app.route('/admin/users/<uid2>/reset', methods=['POST'])
def admin_reset_pw(uid2):
    pw = request.form.get('new_password','')
    try:
        update_user(current_user(), uid2, {'password': pw})
    except ApiError as e:
        return _admin_msg(e.detail, 'err')
    log_audit('PASSWORD_RESET', 'user', uid2, 'Admin password reset')
    return _admin_msg('Password reset; the user must change it at next sign-in', 'ok')

@app.route('/admin/users/<uid2>/edit', methods=['POST'])
def admin_edit_user(uid2):
    f = request.form
    if not f.get('name','').strip() or not f.get('username','').strip() or not f.get('role','').strip():
        return _admin_msg('Name, username and role are required', 'err')
    try:
        update_user(current_user(), uid2, {'full_name': f.get('name').strip(), 'username': f.get('username').strip(),
                                           'role': f.get('role').strip(), 'dept_code': f.get('dept', '').strip(),
                                           'emp_code': f.get('emp_code', '').strip()})
    except ApiError as e:
        return _admin_msg(e.detail, 'err')
    return _admin_msg('User updated successfully', 'ok')

@app.route('/admin/users/<uid2>/toggle', methods=['POST'])
def admin_toggle_user(uid2):
    u = current_user()
    db = get_master_conn()
    target = db.execute("SELECT * FROM users WHERE id=?", (uid2,)).fetchone()
    if not target: return _admin_msg('User not found', 'err')
    if not perm.can_manage_user(u, target['dept_code'], target['role']):
        return _admin_msg('Access denied', 'err')
    if uid2 == u['id']:
        return _admin_msg('You cannot disable your own account', 'err')
    new_active = 0 if target['active'] else 1
    db.execute("UPDATE users SET active=? WHERE id=?", (new_active, uid2))
    db.commit()
    log_audit('USER_ENABLE' if new_active else 'USER_DISABLE', 'user', uid2, f'active={new_active}')
    return _admin_msg(f"User {'enabled' if new_active else 'disabled'} successfully", 'ok')

@app.route('/admin/users/<uid2>/clear_lock', methods=['POST'])
def admin_clear_lock(uid2):
    u = current_user()
    db = get_master_conn()
    target = db.execute("SELECT * FROM users WHERE id=?", (uid2,)).fetchone()
    if not target: return _admin_msg('User not found', 'err')
    if not perm.can_manage_user(u, target['dept_code'], target['role']):
        return _admin_msg('Access denied', 'err')
    db.execute("UPDATE users SET locked_until='', failed_logins=0 WHERE id=?", (uid2,))
    db.execute("DELETE FROM login_attempts WHERE username=?", (target['username'],))
    db.commit()
    log_audit('USER_UNLOCK', 'user', uid2, f"Cleared login lock for {target['username']}")
    return _admin_msg(f"Login lock cleared for @{target['username']}", 'ok')

# ── TAB PERMISSIONS API ──────────────────────────────────────────────────────
@app.route('/api/tab_permissions', methods=['GET'])
def get_tab_permissions():
    db = get_master_conn()
    rows = [dict(r) for r in db.execute(
        "SELECT * FROM tab_permissions ORDER BY role, tab").fetchall()]
    db.close()
    return jsonify(rows)

@app.route('/api/tab_permissions', methods=['POST'])
def save_tab_permissions():
    data = request.get_json() or []
    db = get_master_conn()
    for row in data:
        role = row.get('role','').strip()
        tab  = row.get('tab','').strip()
        if not role or not tab: continue
        db.execute(
            "INSERT INTO tab_permissions(role,tab,visible,can_write,can_delete) VALUES(?,?,?,?,?) "
            "ON CONFLICT(role,tab) DO UPDATE SET visible=excluded.visible,"
            "can_write=excluded.can_write,can_delete=excluded.can_delete",
            (role, tab, int(row.get('visible',1)),
             int(row.get('can_write',1)), int(row.get('can_delete',0))))
    log_audit('TAB_PERMS_SAVE','tab_permissions','','Saved tab permission matrix')
    db.commit(); db.close()
    return jsonify({'ok': True})

def _admin_msg(msg, msg_type):
    return _render_admin(msg, msg_type)

# ── SYSTEM ADMINISTRATION (master_admin) ───────────────────────────────────
def _age_seconds(iso):
    try:
        return int((datetime.datetime.now() - datetime.datetime.fromisoformat(iso)).total_seconds())
    except (TypeError, ValueError):
        return None


@app.route('/api/health')
def health():
    dbs = {}
    for p in backups.db_files(DATA_DIR):
        name = os.path.basename(p)
        c = sqlite3.connect(p)
        try:
            counts = {t_: c.execute(f'SELECT COUNT(*) FROM "{t_}"').fetchone()[0] for t_ in dbcore.tables(c)}
            mism = asg.mismatches(c) if name != 'master.db' else {}
        finally:
            c.close()
        dbs[name] = {'migration_version': migrations.version_of(p), 'rows': counts,
                     'schema_diff': migrations.schema_diff(p), 'assignment_mismatch': mism}
    bl = backups.list_backups(CFG)
    s = STARTUP.get('sentinel') or {}
    return jsonify({
        'status': 'ok', 'data_dir': DATA_DIR, 'persistent': STARTUP.get('persistent'),
        'sentinel': {'id': s.get('id'), 'age_seconds': _age_seconds(s.get('created_at'))},
        'process_started': PROCESS_STARTED.isoformat(timespec='seconds'),
        'secret_key_source': SECRET_KEY_SOURCE,
        'cookies': {'samesite': CFG.COOKIE_SAMESITE, 'secure': CFG.SECURE_COOKIES, 'session_hours': CFG.SESSION_HOURS},
        'trusted_proxies': CFG.TRUSTED_PROXIES, 'remote_addr': request.remote_addr,
        'x_forwarded_for': request.headers.get('X-Forwarded-For', ''),
        'databases': dbs,
        'last_backup': {'id': bl[0]['id'], 'age_seconds': _age_seconds(bl[0]['created_at'])} if bl else None,
        'backups_kept': len(bl),
        'restore': STARTUP.get('restore'), 'restore_failed': backups.last_restore_failure(CFG),
        'restore_pending': os.path.isdir(CFG.RESTORE_PENDING),
        'calendar_range': cal.supported_range(),
    })


@app.route('/api/admin/backup', methods=['GET', 'POST'])
def admin_backup():
    if request.method == 'GET':
        return jsonify([{k: b[k] for k in ('id', 'kind', 'created_at', 'pinned', 'note')} | {'files': sorted(b['files'])}
                        for b in backups.list_backups(CFG)])
    bid = take_backup('manual', (request.get_json(silent=True) or {}).get('note', ''))
    log_audit('BACKUP_CREATE', 'backup', bid, 'Manual backup')
    return jsonify({'id': bid})


@app.route('/api/admin/backup/<bid>/download')
def admin_backup_download(bid):
    """The one sanctioned download (owner-only, audited): used to take a
    production backup for the checkpoint 1a dry run. Not offered in the UI."""
    import zipfile
    bdir = backups.find_backup(CFG, bid)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
        for fn in sorted(os.listdir(bdir)):
            z.write(os.path.join(bdir, fn), fn)
    buf.seek(0)
    log_audit('BACKUP_DOWNLOAD', 'backup', bid, f'Backup {bid} downloaded from {request.remote_addr}')
    return send_file(buf, mimetype='application/zip', as_attachment=True, download_name=f'mpcp-backup-{bid}.zip')


@app.route('/api/admin/restore-stage', methods=['POST'])
def admin_restore_stage():
    uploads = {}
    for f in request.files.getlist('files'):
        uploads[os.path.basename(f.filename or '')] = f.read()
    try:
        out = backups.stage_restore(CFG, uploads)
    except backups.BackupError as e:
        raise ApiError(e.code, e.message, **e.details)
    log_audit('RESTORE_STAGE', 'backup', 'staged', f"Staged restore of {', '.join(out['staged'])}")
    return jsonify({**out, 'message': 'Restore pending; applies on next restart'})


@app.route('/api/admin/migrate-dry-run', methods=['POST'])
def admin_migrate_dry_run():
    copy_dir = os.path.join(CFG.REPORTS_DIR, f'dry-run-{datetime.datetime.now():%Y%m%d-%H%M%S}')
    report = migrations.dry_run(CFG, copy_dir)
    for f in os.listdir(copy_dir):
        if f.endswith('.db'):
            os.remove(os.path.join(copy_dir, f))
    log_audit('MIGRATE_DRY_RUN', 'system', '', f'Dry run report in {copy_dir}')
    return jsonify({'report_dir': copy_dir, 'databases': report})


# ── ASSIGNMENTS AND TRANSFERS (checkpoint 1b) ──────────────────────────────
@app.route('/api/assignments')
def assignments_api():
    db = get_db()
    kind = request.args.get('kind', 'cp')
    if kind not in ('cp', 'mp'):
        raise ApiError('bad_request', 'kind must be cp or mp')
    q = f"SELECT a.*, e.name emp_name, e.emp_code FROM {kind}_assignments a LEFT JOIN employees e ON e.id=a.emp_id WHERE 1=1"
    args = []
    for k in (f'{kind}_id', 'emp_id'):
        if request.args.get(k):
            q += f' AND a.{k}=?'; args.append(request.args[k])
    if request.args.get('open') == '1':
        q += ' AND a.valid_to IS NULL'
    return jsonify(R(db.execute(q + ' ORDER BY a.valid_from DESC', args).fetchall()))


@app.route('/api/employees/<eid>/transfer', methods=['GET', 'POST'])
def employee_transfer(eid):
    db = get_db()
    if request.method == 'GET':
        return jsonify(asg.transfer_preview(db, eid))
    d = request.json or {}
    target = (d.get('target_dept') or '').strip().lower()
    src = g.dept_code
    tgt_path = get_dept_db_path(target)
    if not os.path.exists(tgt_path):
        m = get_master_conn()
        if not m.execute('SELECT 1 FROM departments WHERE code=?', (target,)).fetchone():
            raise ApiError('not_found', f'Department {target} not found')
        _init_dept_db(tgt_path)
    db.close()
    res = asg.transfer(g.dept_path, MASTER_DB, tgt_path, src, target, eid, d.get('effective_date'), current_user())
    return jsonify({'ok': True, **res})


# ── DM-3: performance datasets and the import engine (MPCP_DATA_MANAGEMENT_PLAN.md) ──
from services import import_engine as engine, dataset_service as dsvc  # noqa: E402

UPLOAD_TYPES = ('.xlsx', '.xlsm', '.csv')
from services import master_import as mimp  # noqa: E402


def _master_conn():
    return _track(dbcore.connect(MASTER_DB))


def _save_upload(f, ext):
    tmp_dir = os.path.join(CFG.DATA_DIR, 'imports', '_upload')
    os.makedirs(tmp_dir, exist_ok=True)
    tmp = os.path.join(tmp_dir, uuid.uuid4().hex + ext)
    f.save(tmp)
    return tmp


def _drop_upload(tmp):
    try:
        os.remove(tmp)  # OD-DM12: only the mapped columns are kept, never the original file
    except OSError:
        pass


def _kind_cap(kind):
    """C.10 E25: who may read, preview and commit a batch of this kind."""
    if kind.startswith('dataset/'):
        return 'perf.import'
    return mimp.capability_for(kind)


def _require_cap(cap):
    u = current_user()
    if not perm.has(cap, u):
        who = perm.GRANTED_BY.get(cap, 'master_admin')
        raise ApiError('forbidden_capability', f'Requires {cap} ({who})', status=403, capability=cap, granted_by=who)


def _batch_db(bid):
    """The connection that holds this batch: the department DB, or master.db for
    departments / lookups batches (masters.manage)."""
    db = get_db()
    r = db.execute('SELECT kind FROM import_batches WHERE id=?', (bid,)).fetchone()
    if r:
        _require_cap(_kind_cap(r['kind']))
        return db, r['kind']
    if perm.has('masters.manage', current_user()):
        m = _master_conn()
        r = m.execute('SELECT kind FROM import_batches WHERE id=?', (bid,)).fetchone()
        if r:
            return m, r['kind']
    raise ApiError('not_found', f'Import batch {bid} not found', status=404)


def _uname():
    return (current_user() or {}).get('username', '')


def _dataset_id_for_code(db, code):
    row = db.execute('SELECT id FROM perf_datasets WHERE code=? AND is_current=1', (code.upper(),)).fetchone()
    if not row:
        raise ApiError('not_found', f'Dataset {code} not found', status=404)
    return row['id']


def _csv_response(text, name):
    from flask import Response
    return Response('﻿' + text, mimetype='text/csv',
                    headers={'Content-Disposition': f'attachment; filename="{name}"'})


@app.route('/api/datasets', methods=['GET', 'POST'])
def datasets_api():
    db = get_db()
    if request.method == 'GET':
        return jsonify(dsvc.list_definitions(db))
    body = request.json or {}
    with atomic_with_master(db):
        d = dsvc.create_definition(db, body, _uname())
        log_audit('DATASET_CREATE', 'dataset', d['id'], f"Created dataset {d['code']}", conn=db, new=body)
    return jsonify(d)


@app.route('/api/datasets/<did>', methods=['GET', 'PUT'])
def dataset_api(did):
    db = get_db()
    if request.method == 'GET':
        return jsonify(dsvc.get_definition(db, did))
    body = request.json or {}
    old = dsvc.get_definition(db, did)
    with atomic_with_master(db):
        d = dsvc.update_definition(db, did, body, _uname())
        log_audit('DATASET_UPDATE', 'dataset', did, f"Dataset {d['code']} version {d['version']}", conn=db,
                  old=old, new=body, reason=body.get('reason', ''))
    return jsonify(d)


@app.route('/api/datasets/<did>/deactivate', methods=['POST'])
def dataset_deactivate(did):
    db = get_db()
    reason = (request.json or {}).get('reason', '').strip()
    if not reason:
        raise ApiError('reason_required', 'A reason is required to deactivate a dataset')
    with atomic_with_master(db):
        dsvc.deactivate_definition(db, did)
        log_audit('DATASET_DEACTIVATE', 'dataset', did, 'Dataset deactivated; its CPs are released', conn=db,
                  reason=reason)
    return jsonify(dsvc.get_definition(db, did))


@app.route('/api/datasets/<did>/expected_columns.csv')
def dataset_expected_columns(did):
    db = get_db()
    defn = dsvc.runtime_definition(db, did)
    return _csv_response(engine.expected_columns_csv(defn), f"{defn['code']}_expected_columns.csv")


@app.route('/api/datasets/<did>/missing')
def dataset_missing(did):
    db = get_db()
    dsvc.get_definition(db, did)
    page = max(1, int(request.args.get('page', 1) or 1))
    per = max(1, min(int(request.args.get('per_page', 100) or 100), engine.PAGE_MAX))
    total = db.execute('SELECT COUNT(*) FROM ds_records WHERE dataset_id=? AND missing_since IS NOT NULL '
                       'AND deactivated_at IS NULL', (did,)).fetchone()[0]
    rows = R(db.execute('SELECT record_key, event_date, period_key, status, raw_status, missing_since, last_batch '
                        'FROM ds_records WHERE dataset_id=? AND missing_since IS NOT NULL AND deactivated_at IS NULL '
                        'ORDER BY event_date, record_key LIMIT ? OFFSET ?', (did, per, (page - 1) * per)).fetchall())
    return jsonify({'rows': rows, 'page': {'page': page, 'per_page': per, 'total': total}})


@app.route('/api/datasets/<did>/records/deactivate', methods=['POST'])
def dataset_records_deactivate(did):
    db = get_db()
    d = request.json or {}
    keys = d.get('record_keys') or []
    reason = (d.get('reason') or '').strip()
    dsvc.get_definition(db, did)
    running = engine.running(db)
    if running:
        raise engine.import_running_error(running)
    with atomic_with_master(db):
        n = dsvc.deactivate_records(db, did, keys, reason, _uname())
        log_audit('DATASET_RECORDS_DEACTIVATE', 'dataset', did, f'{n} records deactivated', conn=db, reason=reason,
                  new={'record_keys': keys[:200]})
    return jsonify({'deactivated': n})


@app.route('/api/imports/preview', methods=['POST'])
def imports_preview():
    kind = (request.form.get('kind') or '').strip()
    if mimp.is_master_kind(kind):
        _require_cap(mimp.capability_for(kind))
        f = request.files.get('file')
        if not f or not f.filename:
            raise ApiError('bad_request', 'Choose a file to upload')
        ext = os.path.splitext(f.filename)[1].lower()
        if ext not in UPLOAD_TYPES:
            raise ApiError('file_type', f"Unsupported file type '{ext or '(none)'}'; upload .xlsx or .csv")
        db = get_db()
        tmp = _save_upload(f, ext)
        try:
            return jsonify(mimp.preview(db, _master_conn(), CFG, current_user(), kind, tmp, f.filename,
                                        owners_mode=request.form.get('owners', 'add')))
        finally:
            _drop_upload(tmp)
    if not kind.startswith('dataset/'):
        raise ApiError('bad_request', f"kind must be 'dataset/<code>' or one of {', '.join(mimp.MASTER_KINDS)}")
    f = request.files.get('file')
    if not f or not f.filename:
        raise ApiError('bad_request', 'Choose a file to upload')
    ext = os.path.splitext(f.filename)[1].lower()
    if ext not in UPLOAD_TYPES:
        raise ApiError('file_type', f"Unsupported file type '{ext or '(none)'}'; upload .xlsx or .csv")
    db = get_db()
    engine.expire(db, CFG)
    did = _dataset_id_for_code(db, kind.split('/', 1)[1])
    if request.form.get('mode') == 'full_replace' and not perm.has('perf.delete', current_user()):
        raise ApiError('forbidden_capability', 'FULL REPLACEMENT requires perf.delete (dept_admin)', status=403,
                       capability='perf.delete', granted_by='dept_admin')
    tmp_dir = os.path.join(CFG.DATA_DIR, 'imports', '_upload')
    os.makedirs(tmp_dir, exist_ok=True)
    tmp = os.path.join(tmp_dir, uuid.uuid4().hex + ext)
    f.save(tmp)
    try:
        res = engine.preview(db, CFG, current_user(), did, tmp, f.filename,
                             mode=request.form.get('mode', 'upsert'), sheet=request.form.get('sheet') or None,
                             table=request.form.get('table') or None,
                             manual_window=(request.form.get('window_from') or None,
                                            request.form.get('window_to') or None))
    finally:
        try:
            os.remove(tmp)  # OD-DM12: only the mapped columns are kept, never the original file
        except OSError:
            pass
    return jsonify(res)


@app.route('/api/imports')
def imports_list():
    db = get_db()
    engine.expire(db, CFG)
    u = current_user()
    out = [b for b in engine.list_batches(db, '') if perm.has(_kind_cap(b['kind']), u)]
    if perm.has('masters.manage', u):
        m = _master_conn()
        engine.expire(m, CFG)
        out += engine.list_batches(m, '')
    return jsonify(sorted(out, key=lambda b: b['created_at'] or '', reverse=True))


@app.route('/api/imports/<kind>/template')
def imports_template(kind):
    if not mimp.is_master_kind(kind):
        raise ApiError('not_found', f'No template for {kind}', status=404)
    from flask import Response
    return Response(mimp.template(kind, _master_conn()),
                    mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                    headers={'Content-Disposition': f'attachment; filename="{kind}_template.xlsx"'})


@app.route('/api/imports/pending_review_count')
def imports_pending_review_count():
    return jsonify({'count': engine.pending_review_count(get_db())})


@app.route('/api/imports/<bid>')
def import_detail(bid):
    db, _ = _batch_db(bid)
    a = request.args
    return jsonify(engine.get_batch(db, bid, page=a.get('page', 1), per_page=a.get('per_page', 100),
                                    outcome=a.get('outcome') or None, q=a.get('q') or None))


@app.route('/api/imports/<bid>/rejected.csv')
def import_rejected_csv(bid):
    db, _ = _batch_db(bid)
    return _csv_response(engine.rejected_csv(db, bid), f'rejected_rows_{bid}.csv')


@app.route('/api/imports/<bid>/commit', methods=['POST'])
def import_commit(bid):
    bdb, kind = _batch_db(bid)
    if mimp.is_master_kind(kind):
        return jsonify(mimp.commit(get_db(), _master_conn(), CFG, current_user(), bid, master_path=MASTER_DB))
    db = bdb
    b = db.execute('SELECT mode, kind, coverage_from, coverage_to, status FROM import_batches WHERE id=?',
                   (bid,)).fetchone()
    backup_id = reason = None
    if b and b['mode'] == 'full_replace' and b['status'] in engine.COMMITTABLE:
        # C.4: FULL REPLACEMENT needs perf.delete, a typed confirmation, a reason and a pinned backup
        u = current_user()
        if not perm.has('perf.delete', u):
            raise ApiError('forbidden_capability', 'FULL REPLACEMENT requires perf.delete (dept_admin)', status=403,
                           capability='perf.delete', granted_by='dept_admin')
        d = request.json or {}
        expected = f"{b['kind'].split('/', 1)[1]} {b['coverage_from']}..{b['coverage_to']}"
        if (d.get('confirm') or '').strip() != expected:
            raise ApiError('confirm_mismatch', f'Type {expected} to confirm the replacement', expected=expected)
        reason = (d.get('reason') or '').strip()
        if not reason:
            raise ApiError('reason_required', 'A reason is required for FULL REPLACEMENT')
        backup_id = take_backup('pre-delete', f'before FULL REPLACEMENT {expected} in {g.dept_code}')
    return jsonify(engine.commit(db, CFG, current_user(), bid, master_path=MASTER_DB, backup_id=backup_id,
                                 replace_reason=reason))


@app.route('/api/imports/<bid>/repreview', methods=['POST'])
def import_repreview(bid):
    db, kind = _batch_db(bid)
    if mimp.is_master_kind(kind):
        raise ApiError('repreview_not_supported', 'Re-preview is for dataset imports only; upload the file again',
                       status=409, kind=kind)
    return jsonify(engine.repreview(db, CFG, current_user(), bid, (request.json or {}).get('mode')))


@app.route('/api/imports/<bid>/decisions', methods=['PUT'])
def import_decisions(bid):
    db, _ = _batch_db(bid)
    u = current_user()
    engine.set_decisions(db, bid, (request.json or {}).get('decisions') or [], u, perm.has('datasets.manage', u))
    return jsonify(engine.get_batch(db, bid))


@app.route('/api/imports/<bid>/submit_review', methods=['POST'])
def import_submit_review(bid):
    db, _ = _batch_db(bid)
    engine.submit_review(db, bid)
    return jsonify(engine.get_batch(db, bid))


@app.route('/api/imports/<bid>/undo', methods=['POST'])
def import_undo(bid):
    bdb, kind = _batch_db(bid)
    reason = ((request.json or {}).get('reason') or '').strip()
    if mimp.is_master_kind(kind):
        _require_cap(mimp.capability_for(kind))
        return jsonify(mimp.undo(get_db(), _master_conn(), current_user(), bid, reason, master_path=MASTER_DB))
    _require_cap('datasets.manage')
    return jsonify(engine.undo(bdb, current_user(), bid, reason, master_path=MASTER_DB))


# ── DM-4: derived results, conflicts, held months, drill-through (MPCP_DATA_MANAGEMENT_PLAN.md C.1, C.7, F.7) ──
from services import derivation as dv  # noqa: E402


def _records_for(db, pid):
    """F.5 / F.7.16: every active record behind a derived result, with a counted flag.
    The connection's perf view limits staff to their own rows (OD6)."""
    row = db.execute('SELECT * FROM perf WHERE id=?', (pid,)).fetchone()
    u = current_user()
    if not row:
        if perm.system_role(u.get('role')) == 'staff':
            raise ApiError('forbidden_capability', 'You can only view records behind your own results', status=403)
        raise ApiError('not_found', f'Result {pid} not found', status=404)
    key = (row['emp_id'], row['cp_id'], row['period_key'])
    link = dv.linked(db).get(row['cp_id'])
    src = row['source'] or ''
    ds_code = src.split(':', 1)[1] if src.startswith('dataset:') else (link[1] if link else None)
    ds = db.execute('SELECT id FROM perf_datasets WHERE code=? AND is_current=1', (ds_code,)).fetchone() if ds_code else None
    if not ds:
        return row, key, None, []
    recs = R(db.execute("SELECT record_key, event_date, location_code, sector_code, raw_status, status, emp_id, "
                        "missing_since, data_json FROM ds_records WHERE dataset_id=? AND emp_id=? AND cp_id=? "
                        "AND period_key=? AND deactivated_at IS NULL "
                        "ORDER BY CASE status WHEN 'NC' THEN 0 WHEN 'C' THEN 1 ELSE 2 END, event_date, record_key",
                        (ds['id'], *key)).fetchall())
    for r in recs:
        r['counted'] = r['status'] in ('C', 'NC')
        r['emp_code'] = json.loads(r.pop('data_json')).get('Emp_Code', '')
    return row, key, ds['id'], recs


@app.route('/api/datasets/records')
def dataset_records():
    db = get_db()
    row, key, ds_id, recs = _records_for(db, request.args.get('perf_id', ''))
    held = None
    if ds_id:
        h = db.execute('SELECT reason, since_batch FROM ds_held WHERE emp_id=? AND cp_id=? AND period_key=?',
                       key).fetchone()
        held = dict(h) if h else None
    counted = sum(1 for r in recs if r['counted'])
    page = max(1, int(request.args.get('page', 1) or 1))
    per = max(1, min(int(request.args.get('per_page', 100) or 100), engine.PAGE_MAX))
    return jsonify({'perf': dict(row), 'records': recs[(page - 1) * per: page * per], 'counted': counted,
                    'total': row['total'], 'held': held, 'matches': held is not None or counted == row['total'],
                    'page': {'page': page, 'per_page': per, 'total': len(recs)}})


@app.route('/api/datasets/records.csv')
def dataset_records_csv():
    db = get_db()
    row, key, ds_id, recs = _records_for(db, request.args.get('perf_id', ''))
    import io as _io
    buf = _io.StringIO()
    w = csv.writer(buf)
    w.writerow(['record_key', 'event_date', 'branch', 'sector', 'raw_status', 'status', 'counted', 'emp_code'])
    for r in recs:
        w.writerow([engine.csv_safe(str(x)) for x in (r['record_key'], r['event_date'], r['location_code'],
                                                       r['sector_code'], r['raw_status'], r['status'],
                                                       'yes' if r['counted'] else 'no', r['emp_code'])])
    return _csv_response(buf.getvalue(), f"records_{row['cp_ref']}_{row['period_key'].replace('/', '_')}.csv")


@app.route('/api/datasets/conflicts')
def dataset_conflicts():
    db = get_db()
    return jsonify(R(db.execute("""SELECT c.*, e.emp_code, cp.ref AS cp_ref, p.total AS manual_total,
                                   p.compliant AS manual_compliant, p.status AS manual_status, p.source AS manual_source
                                   FROM ds_conflicts c LEFT JOIN employees e ON e.id=c.emp_id
                                   LEFT JOIN cps cp ON cp.id=c.cp_id
                                   LEFT JOIN perf p ON p.emp_id=c.emp_id AND p.cp_id=c.cp_id AND p.period_key=c.period_key
                                   WHERE c.state IN ('open','keep_manual') ORDER BY c.period_key, cp.ref""").fetchall()))


def _resolve(db, cid, action, reason):
    out = dv.resolve_conflict(db, cid, action, _uname(), reason)
    log_audit('DATASET_CONFLICT_' + action.upper(), 'ds_conflict', cid, f'Conflict {action}', conn=db,
              old=out['before'], reason=reason)
    return out


@app.route('/api/datasets/conflicts/<cid>/resolve', methods=['POST'])
def dataset_conflict_resolve(cid):
    db = get_db()
    d = request.json or {}
    with atomic_with_master(db):
        out = _resolve(db, cid, d.get('action', ''), (d.get('reason') or '').strip())
    return jsonify({'state': out['state']})


@app.route('/api/datasets/conflicts/resolve_bulk', methods=['POST'])
def dataset_conflicts_resolve_bulk():
    """C.10 E29: one decision for every open conflict of a batch (first import onto CPs with history)."""
    db = get_db()
    d = request.json or {}
    reason = (d.get('reason') or '').strip()
    batch_id = str(d.get('batch_id') or '').strip()
    if not batch_id:
        raise ApiError('bad_request', 'batch_id is required: a bulk decision applies to one batch',
                       field='batch_id')
    ids = [r[0] for r in db.execute("SELECT id FROM ds_conflicts WHERE state='open' AND created_batch=?",
                                    (batch_id,))]
    with atomic_with_master(db):
        for cid in ids:
            _resolve(db, cid, d.get('action', ''), reason)
    return jsonify({'resolved': len(ids)})


@app.route('/api/datasets/conflicts/<cid>/release', methods=['POST'])
def dataset_conflict_release(cid):
    """Undo a Keep manual: the key is offered again on the next derivation."""
    db = get_db()
    reason = ((request.json or {}).get('reason') or '').strip()
    if not reason:
        raise ApiError('reason_required', 'A reason is required')
    with atomic_with_master(db):
        cur = db.execute("UPDATE ds_conflicts SET state='open', resolved_by=?, resolved_at=?, reason=? "
                         "WHERE id=? AND state='keep_manual'", (_uname(), datetime.datetime.now().isoformat(), reason, cid))
        if not cur.rowcount:
            raise ApiError('not_found', 'No Keep-manual conflict with this id', status=404)
        log_audit('DATASET_CONFLICT_RELEASE', 'ds_conflict', cid, 'Keep manual released', conn=db, reason=reason)
    return jsonify({'state': 'open'})


@app.route('/api/datasets/<did>/held')
def dataset_held(did):
    db = get_db()
    return jsonify(R(db.execute("""SELECT h.*, e.emp_code, cp.ref AS cp_ref FROM ds_held h
                                   LEFT JOIN employees e ON e.id=h.emp_id LEFT JOIN cps cp ON cp.id=h.cp_id
                                   WHERE h.dataset_id=? ORDER BY h.period_key, cp.ref""", (did,)).fetchall()))


def _rederive(db, keys, reason, action):
    running = engine.running(db)
    if running:
        raise engine.import_running_error(running)
    with atomic_with_master(db):
        res = dv.derive(db, keys, force_reviewed=True)
        dv.reconcile(db, [c['key'] for c in res['changed']] + [r['key'] for r in res['removed']])
        log_audit(action, 'dataset', 'derivation', f"{len(res['changed'])} changed, {len(res['removed'])} removed, "
                  f"{len(res['conflicts'])} conflicts", conn=db, reason=reason)
    return {'changed': len(res['changed']), 'removed': len(res['removed']), 'conflicts': len(res['conflicts']),
            'locked': len(res['locked'])}


@app.route('/api/datasets/<did>/held_months/rederive', methods=['POST'])
def dataset_held_rederive(did):
    """F.7.4 Re-derive now: apply the held reviewed-month changes (an explicit admin tick)."""
    db = get_db()
    d = request.json or {}
    reason = (d.get('reason') or '').strip()
    if not reason:
        raise ApiError('reason_required', 'A reason is required')
    q_, args = "SELECT emp_id, cp_id, period_key FROM ds_held WHERE dataset_id=? AND reason='reviewed_month'", [did]
    if d.get('period_key'):
        q_ += ' AND period_key=?'
        args.append(d['period_key'])
    keys = {tuple(r) for r in db.execute(q_, args)}
    return jsonify(_rederive(db, keys, reason, 'DATASET_REDERIVE_HELD'))


@app.route('/api/datasets/<did>/recompute', methods=['POST'])
def dataset_recompute(did):
    """Recompute the results of one period (or all) from the stored records."""
    db = get_db()
    dsvc.get_definition(db, did)
    d = request.json or {}
    reason = (d.get('reason') or '').strip()
    if not reason:
        raise ApiError('reason_required', 'A reason is required')
    q_, args = 'SELECT DISTINCT emp_id, cp_id, period_key FROM ds_records WHERE dataset_id=?', [did]
    if d.get('period_key'):
        q_ += ' AND period_key=?'
        args.append(d['period_key'])
    keys = {tuple(r) for r in db.execute(q_, args) if r[2]}
    pq, pargs = "SELECT emp_id, cp_id, period_key FROM perf WHERE source=?", ['dataset:' + dsvc.get_definition(db, did)['code']]
    if d.get('period_key'):
        pq += ' AND period_key=?'
        pargs.append(d['period_key'])
    keys |= {tuple(r) for r in db.execute(pq, pargs)}
    return jsonify(_rederive(db, keys, reason, 'DATASET_RECOMPUTE'))


@app.route('/api/cps/<cid>/owners/<emp_code>/valid_from', methods=['POST'])
def cp_owner_valid_from(cid, emp_code):
    """Back-date an open ownership (C.9; E20): only to a date with no overlapping
    interval for the same (CP, employee) pair; audited. Lets history that predates
    the assignment pass the owner-on-date check."""
    db = get_db()
    d = request.json or {}
    new_from = cal.parse_ad(d.get('valid_from') or '').isoformat()
    reason = (d.get('reason') or '').strip()
    if not reason:
        raise ApiError('reason_required', 'A reason is required')
    emp = db.execute('SELECT id FROM employees WHERE emp_code=? AND deleted_at IS NULL', (emp_code,)).fetchone()
    if not emp:
        raise ApiError('emp_not_found', f'Employee {emp_code} not found')
    with atomic_with_master(db):
        a = db.execute("SELECT * FROM cp_assignments WHERE cp_id=? AND emp_id=? AND responsibility='owner' "
                       "AND valid_to IS NULL ORDER BY valid_from DESC LIMIT 1", (cid, emp['id'])).fetchone()
        if not a:
            raise ApiError('not_found', f'{emp_code} is not a current owner of this CP', status=404)
        if new_from >= a['valid_from']:
            raise ApiError('bad_request', f"The new start {new_from} must be earlier than {a['valid_from']}")
        clash = db.execute("SELECT valid_from, valid_to FROM cp_assignments WHERE cp_id=? AND emp_id=? AND id<>? "
                           "AND responsibility='owner' AND COALESCE(valid_to,'9999-12-31') >= ? AND valid_from < ?",
                           (cid, emp['id'], a['id'], new_from, a['valid_from'])).fetchone()
        if clash:
            raise ApiError('assignment_overlap', f"{emp_code} already has an ownership from {clash['valid_from']} to "
                           f"{clash['valid_to']} in that period", status=409)
        db.execute('UPDATE cp_assignments SET valid_from=? WHERE id=?', (new_from, a['id']))
        log_audit('ASSIGNMENT_BACKDATE', 'cp_assignment', str(a['id']), f'{emp_code} owner from {new_from}', conn=db,
                  old={'valid_from': a['valid_from']}, new={'valid_from': new_from}, reason=reason)
    return jsonify({'ok': True, 'valid_from': new_from})


@app.route('/api/cps/<cid>/primary_owner', methods=['POST'])
def cp_primary_owner(cid):
    """F.7.15 / B.2 rule 6: name the primary owner of a CP (one per CP, E20); audited."""
    from services import relation_import as rel
    db = get_db()
    d = request.json or {}
    emp = db.execute('SELECT id, emp_code FROM employees WHERE emp_code=? AND deleted_at IS NULL',
                     ((d.get('emp_code') or '').strip(),)).fetchone()
    if not emp:
        raise ApiError('emp_not_found', f"Employee {d.get('emp_code')} not found")
    with atomic_with_master(db):
        before = rel.set_primary_owner(db, 'cp', cid, emp['id'])
        log_audit('CP_PRIMARY_OWNER', 'cp', cid, f"Primary owner {emp['emp_code']}", conn=db,
                  old={'primary_emp_id': before}, new={'primary_emp_id': emp['id']}, reason=d.get('reason', ''))
    return jsonify({'ok': True, 'primary': emp['emp_code']})

IMPORT_GUARD_EXEMPT = {'logout', 'change_password', 'switch_dept'}


def _import_running_for(u):
    """C.10 E3: while a batch commits in this department (from the app or a CLI
    process), other writes get import_running at once instead of Busy after 5 s."""
    dept = (request.args.get('dept') or u.get('active_dept')) if is_master_admin(u) else u.get('dept_code')
    if not dept:
        return None
    path = get_dept_db_path(dept)
    if not os.path.exists(path):
        return None
    c = dbcore.connect(path)
    try:
        return engine.running(c)
    finally:
        c.close()


def _daily_backup_loop():
    """Take the scheduled backup, once a day, from the process that is serving.

    A minute's granularity is plenty for a clock time: `backups.run_daily` keys
    on the date, so a minute missed is not a day missed, and calling it often is
    how a restart catches up rather than skips.

    Only this process runs it, because the app lock was taken before bootstrap
    and a second MPCP refuses to start. It is a daemon thread, so it never holds
    shutdown open, and it catches everything — a backup that fails is a line in
    the log and another attempt tomorrow, never a dead application.
    """
    while True:
        time.sleep(60)
        try:
            m = backups.run_daily(CFG)
            if m:
                print(f"[BACKUP] scheduled backup {m['id']}")
                log_audit('BACKUP_DAILY', 'backup', m['id'],
                          f"Scheduled backup at {CFG.BACKUP_DAILY_AT}")
        except Exception as e:                       # noqa: BLE001 - see the docstring
            print(f'[BACKUP] scheduled backup failed: {e}', file=sys.stderr)


def serve():
    # the app lock was taken before bootstrap() (see the end of STARTUP)
    if not ensure_admin() and not CFG.ALLOW_NO_ADMIN:
        print('[STARTUP] no_admin: no active master_admin account exists\n'
              '  fix: python tools/create_admin.py --username admin --password-stdin\n'
              '       (or set MPCP_ADMIN_INITIAL_PASSWORD, or MPCP_ALLOW_NO_ADMIN=1)', file=sys.stderr)
        raise SystemExit(1)
    print(f'  MPCP on http://{CFG.HOST}:{CFG.PORT}  data: {DATA_DIR}  key source: {SECRET_KEY_SOURCE}')
    if CFG.BACKUP_DAILY_AT:
        threading.Thread(target=_daily_backup_loop, daemon=True, name='mpcp-daily-backup').start()
        print(f'  daily backup at {CFG.BACKUP_DAILY_AT} (MPCP_BACKUP_DAILY_AT="" turns it off)')
    else:
        print('  daily backup off (MPCP_BACKUP_DAILY_AT is empty)')
    # N8: Werkzeug's own documentation says its server is not for production, and
    # it has no request-size limit and no slow-client protection. Waitress is pure
    # Python, runs on Windows, and serves one process with a thread pool - which is
    # the only shape this data layer allows (see CFG.THREADS). There is deliberately
    # no fall back to app.run: a silent downgrade to the development server is the
    # defect, not the remedy.
    try:
        from waitress import serve as _wsgi
    except ImportError:
        print('[STARTUP] wsgi_missing: waitress is not installed\n'
              '  fix: pip install -r requirements.txt', file=sys.stderr)
        raise SystemExit(1)
    print(f'  serving with waitress, {CFG.THREADS} threads '
          f'(MPCP_THREADS); put TLS and request limits in front of it')
    _wsgi(app, host=CFG.HOST, port=CFG.PORT, threads=CFG.THREADS, ident='MPCP')


if __name__ == '__main__':
    serve()