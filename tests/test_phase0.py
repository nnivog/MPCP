"""Phase 0 gate tests: security, configuration, migrations, backup and restore."""
import hashlib
import io
import json
import os
import re
import sqlite3
import subprocess
import sys

import pytest

from conftest import A, DATA, ROOT, Client, login, master_db, dept_db
from database import backup, core, runner
from services import errors


#: the newest migration a department DB should reach. Derived from the registry so
#: adding a migration does not silently date these assertions (m0008 did).
LATEST_DEPT_MIGRATION = max(m.ID for m in runner.load_all() if hasattr(m, 'department'))


def sha(path):
    return hashlib.sha256(open(path, 'rb').read()).hexdigest()


# ── SEC-01: no factory password ─────────────────────────────────────────────
def test_sec01_factory_password_forces_change(env):
    m = master_db()
    m.execute("UPDATE users SET password_hash=?, must_change_password=0 WHERE username='heada'",
              (A.hash_password('admin123'),))
    m.commit(); m.close()
    A._post_migration_fixups()
    c = Client(A.app.test_client())
    r = c.c.post('/login', data={'username': 'heada', 'password': 'admin123'})
    assert r.status_code == 302 and r.headers['Location'].endswith('/change_password')
    with c.c.session_transaction() as s:
        c.csrf = s['csrf']
    r = c.get('/api/employees')
    assert r.status_code == 403 and r.get_json()['code'] == 'password_change_required'
    assert c.get('/').status_code == 302
    # change it; then access works
    r = c.c.post('/change_password', data={'current_password': 'admin123', 'new_password': 'Brand-New-Pass-1',
                                           'confirm_password': 'Brand-New-Pass-1', 'csrf_token': c.csrf})
    assert r.status_code == 302
    assert c.get('/api/employees').status_code == 200


def test_sec01_fresh_install_creates_no_admin(env):
    from conftest import wipe
    wipe()
    runner.migrate_all(A.CFG)
    assert A.ensure_admin() is False
    m = master_db()
    assert m.execute('SELECT COUNT(*) FROM users').fetchone()[0] == 0


def test_change_password_rules_inline(staffa):
    r = staffa.c.post('/change_password', data={'current_password': 'wrong', 'new_password': 'short',
                                                'confirm_password': 'x', 'csrf_token': staffa.csrf})
    body = r.get_data(as_text=True)
    assert r.status_code == 400
    assert 'Current password is incorrect' in body and 'at least 10 characters' in body and 'do not match' in body


def test_master_admins_flagged_by_migration(env):
    from conftest import wipe
    wipe()
    m = core.connect(os.path.join(DATA, 'master.db'))
    runner.migrate_db(os.path.join(DATA, 'master.db'), [__import__('database.migrations.m0001_baseline', fromlist=['x'])])
    m.execute("INSERT INTO users(id,username,password_hash,full_name,role) VALUES('x','legacy','s:h','L','master_admin')")
    m.commit(); m.close()
    runner.migrate_all(A.CFG)
    m = master_db()
    assert m.execute("SELECT must_change_password FROM users WHERE id='x'").fetchone()[0] == 1


# ── CSRF, cookies, errors ────────────────────────────────────────────────────
def test_csrf_required_on_mutations(heada):
    r = heada.c.post('/api/mps', json={'ref': 'X-1', 'title': 'x'})
    assert r.status_code == 403 and r.get_json()['code'] == 'csrf_failed'
    assert heada.post('/api/mps', json={'ref': 'X-1', 'title': 'x'}).status_code == 200


def test_logout_is_a_post_with_csrf(heada):
    """A GET /logout would let any third-party page sign the user out."""
    assert heada.c.get('/logout').status_code == 405
    assert heada.c.post('/logout').status_code == 403                  # no CSRF token
    assert heada.post('/logout').status_code == 302
    assert heada.c.get('/api/auth/me').status_code == 401


def test_server_rendered_pages_sign_out_with_their_form_token(admin):
    """The admin panel and the change-password page post the form field, not a header."""
    for path in ('/admin', '/change_password'):
        html = admin.c.get(path).get_data(as_text=True)
        assert 'action="/logout"' in html, path
        assert re.search(r'name="csrf_token" value="[^"]+"', html), path
    token = re.search(r'name="csrf_token" value="([^"]+)"',
                      admin.c.get('/admin').get_data(as_text=True)).group(1)
    assert admin.c.post('/logout', data={'csrf_token': 'wrong'}).status_code == 403
    assert admin.c.post('/logout', data={'csrf_token': token}).status_code == 302
    assert admin.c.get('/api/auth/me').status_code == 401


def test_find_backup_refuses_a_path_outside_the_backup_dir(env):
    b = backup.create_backup(A.CFG, 'manual')
    assert backup.find_backup(A.CFG, b['id'])
    for bad in ('../' + b['id'], '..\\' + b['id'], 'sub/' + b['id'], '.hidden'):
        with pytest.raises(backup.BackupError):
            backup.find_backup(A.CFG, bad)


def test_session_cookie_flags(env):
    c = A.app.test_client()
    r = c.post('/login', data={'username': 'heada', 'password': 'DemoHeadA-2083'})
    cookie = r.headers.get('Set-Cookie', '')
    assert 'HttpOnly' in cookie and 'SameSite=Lax' in cookie


def test_problem_json_and_no_cors(heada):
    r = heada.post('/api/mps', json={'title': 'missing ref'})
    j = r.get_json()
    assert r.mimetype == 'application/problem+json'
    for k in ('type', 'title', 'status', 'detail', 'instance', 'code'):
        assert k in j
    assert not any(h.lower().startswith('access-control-allow') for h in r.headers.keys())


def test_generic_500_hides_exception(heada, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError('secret internal detail')
    monkeypatch.setattr(A, 'enrich_mp', boom)
    r = heada.get('/api/mps')
    j = r.get_json()
    assert r.status_code == 500 and 'secret internal detail' not in r.get_data(as_text=True)
    assert j['code'] == 'server_error' and j['instance'] and j['instance'] in j['detail']


# ── login lockout (SEC-02) ───────────────────────────────────────────────────
def _try(c, user, pw):
    return c.post('/login', data={'username': user, 'password': pw})


def test_sec02_lockout_and_shared_ip(env):
    c = A.app.test_client()
    for _ in range(4):
        assert 'Invalid username or password' in _try(c, 'heada', 'wrong').get_data(as_text=True)
    assert 'Too many attempts' in _try(c, 'heada', 'wrong').get_data(as_text=True)
    r = _try(c, 'heada', 'DemoHeadA-2083')
    assert r.status_code == 401 and 'Too many attempts' in r.get_data(as_text=True)
    # another user's correct password from the same IP is not blocked
    assert _try(c, 'staffa', 'DemoStaffA-2083').status_code == 302
    # unknown usernames behave the same (no enumeration)
    for _ in range(5):
        _try(c, 'nobody', 'x')
    assert 'Too many attempts' in _try(c, 'nobody', 'x').get_data(as_text=True)


def test_admin_clear_lock(env):
    c = A.app.test_client()
    for _ in range(5):
        _try(c, 'staffa', 'wrong')
    adm = login('admin_demo')
    r = adm.c.post('/admin/users/u_staffa/clear_lock', data={'csrf_token': adm.csrf})
    assert r.status_code == 200
    assert _try(A.app.test_client(), 'staffa', 'DemoStaffA-2083').status_code == 302


# ── DB-01: new department works end to end ───────────────────────────────────
def test_db01_new_department_employee_and_entry(admin):
    r = admin.post('/api/departments', json={'code': 'newdept', 'name': 'New Dept'})
    assert r.status_code == 200
    assert admin.post('/api/auth/switch_dept', json={'dept_code': 'newdept'}).status_code == 200
    r = admin.post('/api/employees', json={'name': 'N One', 'emp_code': 'N-1'})
    assert r.status_code == 200, r.get_json()
    assert admin.post('/api/cps', json={'ref': 'N-CP', 'title': 'n', 'target': '95%', 'direction':
                                        'higher_better', 'target_val': 95, 'unit': '%',
                                        'tolerance_pct': 5}).status_code == 200
    r = admin.post('/api/perf/quick', json={'date': '2026-11-10', 'emp_code': 'N-1', 'cp_ref': 'N-CP',
                                            'total': 10, 'compliant': 10})
    assert r.status_code == 200, r.get_json()
    assert r.get_json()['fy'] == '2083-84' and r.get_json()['bs_month'] == 'Kartik'


def test_master_admin_without_department_gets_dept_required(env):
    c = login('admin_demo')
    r = c.get('/api/employees')
    assert r.status_code == 400 and r.get_json()['code'] == 'dept_required'
    assert not os.path.exists(os.path.join(DATA, 'scm.db'))
    # /api/auth/me must still answer: it is what tells the page to show the picker
    me = c.get('/api/auth/me')
    assert me.status_code == 200 and me.get_json()['provisional'] is None


# ── 0.5c SQLite correctness ─────────────────────────────────────────────────
def test_no_positional_inserts():
    src = open(os.path.join(ROOT, 'app.py'), encoding='utf-8').read()
    assert not re.findall(r'INSERT(?: OR \w+)? INTO \w+\s+VALUES', src)
    for f in os.listdir(os.path.join(ROOT, 'database', 'migrations')):
        t = open(os.path.join(ROOT, 'database', 'migrations', f), encoding='utf-8', errors='ignore').read() if f.endswith('.py') else ''
        assert not re.findall(r'INSERT(?: OR \w+)? INTO \w+\s+VALUES', t), f
        assert 'executescript(' not in t.replace('never executescript()', ''), f


def test_single_get_master_conn():
    src = open(os.path.join(ROOT, 'app.py'), encoding='utf-8').read()
    assert src.count('def get_master_conn(') == 1


def test_user_created_after_migration_0002(admin):
    r = admin.post('/api/users', json={'username': 'newuser', 'password': 'Long-Password-9', 'full_name': 'N',
                                       'role': 'user', 'dept_code': 'demo_a'})
    assert r.status_code == 200, r.get_json()


def test_failed_migration_leaves_db_unchanged(env, tmp_path):
    path = str(tmp_path / 'x.db')
    runner.migrate_db(path)
    before = sha(path)

    class Bad:
        ID, NAME = 99, 'bad'

        @staticmethod
        def department(conn, ctx):
            conn.execute('CREATE TABLE should_not_exist(a)')
            conn.execute('THIS IS NOT SQL')
    with pytest.raises(runner.MigrationError):
        runner.migrate_db(path, runner.load_all() + [Bad])
    assert sha(path) == before
    c = sqlite3.connect(path)
    assert c.execute('SELECT MAX(id) FROM schema_migrations').fetchone()[0] == LATEST_DEPT_MIGRATION
    assert c.execute("SELECT COUNT(*) FROM sqlite_master WHERE name='should_not_exist'").fetchone()[0] == 0


def test_legacy_db_migrates_with_empty_schema_diff(tmp_path):
    """A salesmarketing-style legacy file (no entry_date, no photo) becomes current;
    the employees rebuild keeps every row."""
    path = str(tmp_path / 'legacy.db')
    c = sqlite3.connect(path)
    c.execute("CREATE TABLE employees(id TEXT PRIMARY KEY, emp_code TEXT UNIQUE, name TEXT NOT NULL, role TEXT DEFAULT '', "
              "level INTEGER DEFAULT 3, dept TEXT DEFAULT 'Ops', manager_id TEXT, email TEXT DEFAULT '')")
    c.execute("CREATE TABLE perf(id TEXT PRIMARY KEY, fy TEXT NOT NULL, bs_month TEXT NOT NULL, emp_code TEXT, cp_ref TEXT, total INTEGER)")
    c.execute("CREATE TABLE cps(id TEXT PRIMARY KEY, ref TEXT NOT NULL, title TEXT NOT NULL)")
    c.execute("CREATE TABLE cascade_links(id TEXT PRIMARY KEY, parent_emp_id TEXT, parent_cp_id TEXT, child_emp_id TEXT)")
    c.executemany("INSERT INTO employees(id,emp_code,name) VALUES(?,?,?)", [(f'e{i}', f'C{i}', f'N{i}') for i in range(25)])
    c.execute("INSERT INTO cps(id,ref,title) VALUES('c1','CP1','t')")
    c.execute("INSERT INTO perf(id,fy,bs_month,emp_code,cp_ref,total) VALUES('p1','2082-83','Kartik','C1','CP1',5)")
    c.execute("INSERT INTO perf(id,fy,bs_month,emp_code,cp_ref,total) VALUES('p2','2082-83','Kartik','ZZ','CP1',5)")
    c.execute("INSERT INTO cascade_links(id,parent_emp_id,parent_cp_id,child_emp_id) VALUES('l1','e1','c1','e2')")
    c.commit(); c.close()
    runner.migrate_db(path)
    assert runner.schema_diff(path) == []
    c = sqlite3.connect(path)
    assert c.execute('SELECT COUNT(*) FROM employees').fetchone()[0] == 25
    assert c.execute("SELECT superior_emp_id FROM cascade_links").fetchone()[0] == 'e1'
    assert c.execute("SELECT emp_id, cp_id, period_key FROM perf WHERE id='p1'").fetchone() == ('e1', 'c1', '2082-83/M04')
    issues = {r[0] for r in c.execute("SELECT issue FROM migration_report WHERE row_id='p2'")}
    assert 'emp_unresolved' in issues


def test_duplicate_precheck_aborts(tmp_path):
    path = str(tmp_path / 'dup.db')
    c = sqlite3.connect(path)
    c.execute("CREATE TABLE cps(id TEXT PRIMARY KEY, ref TEXT NOT NULL, title TEXT NOT NULL)")
    c.execute("INSERT INTO cps(id,ref,title) VALUES('a','R1','x'),('b','R1','y')")
    c.commit(); c.close()
    with pytest.raises(runner.MigrationError) as ei:
        runner.migrate_db(path, reports_dir=str(tmp_path))
    assert ei.value.code == 'duplicates_found'
    assert os.path.exists(ei.value.details['report'])


def test_migrate_lock_times_out(env):
    lock = core.FileLock(A.CFG.MIGRATE_LOCK).acquire()
    try:
        with pytest.raises(runner.MigrationError) as ei:
            runner.migrate_all(A.CFG, mods=runner.load_all(), lock_wait=0.5)
        assert ei.value.code == 'migrate_lock_held'
    finally:
        lock.release()


# ── 0.9 backup and restore ──────────────────────────────────────────────────
def test_backup_change_restore(env):
    b = backup.create_backup(A.CFG, 'manual')
    path = os.path.join(DATA, 'demo_a.db')
    c = sqlite3.connect(path); before = {r[0] for r in c.execute('SELECT id FROM employees')}
    c.execute("DELETE FROM employees"); c.commit(); c.close()
    plan = backup.restore(A.CFG, b['id'])
    c = sqlite3.connect(path); after = {r[0] for r in c.execute('SELECT id FROM employees')}; c.close()
    assert after == before and plan['pre_restore_backup']
    assert sha(path) == b['files']['demo_a.db']['sha256']


def test_backup_rotation_keeps_pinned(env, monkeypatch):
    monkeypatch.setattr(A.CFG, 'BACKUP_KEEP', 2)
    pinned = backup.create_backup(A.CFG, 'pre-delete')
    for _ in range(4):
        backup.create_backup(A.CFG, 'manual')
    ids = [b['id'] for b in backup.list_backups(A.CFG)]
    assert pinned['id'] in ids and len([b for b in backup.list_backups(A.CFG) if not b['pinned']]) == 2


def test_restore_refused_while_app_running(env):
    b = backup.create_backup(A.CFG, 'manual')
    lock = core.FileLock(A.CFG.APP_LOCK).acquire()
    try:
        r = subprocess.run([sys.executable, os.path.join(ROOT, 'tools', 'restore.py'), b['id'], '--yes',
                            '--data-dir', DATA], capture_output=True, text=True, stdin=subprocess.DEVNULL)
        assert r.returncode == 1 and 'app_running' in r.stderr
    finally:
        lock.release()


def test_restore_failure_on_second_rename_is_all_or_nothing(env):
    b = backup.create_backup(A.CFG, 'manual')
    for name in ('demo_a.db', 'demo_b.db'):
        c = sqlite3.connect(os.path.join(DATA, name)); c.execute("UPDATE employees SET name='changed'"); c.commit(); c.close()
    sums = {n: sha(os.path.join(DATA, n)) for n in ('demo_a.db', 'demo_b.db', 'master.db')}
    m = backup.read_manifest(os.path.join(A.CFG.BACKUP_DIR, b['id']))
    with pytest.raises(backup.BackupError):
        backup.swap_in(A.CFG, os.path.join(A.CFG.BACKUP_DIR, b['id']), m, fault_at=2)
    assert {n: sha(os.path.join(DATA, n)) for n in sums} == sums


def test_staged_restore_rejections_and_failure_folder(env):
    b = backup.create_backup(A.CFG, 'manual')
    bdir = os.path.join(A.CFG.BACKUP_DIR, b['id'])
    files = {n: open(os.path.join(bdir, n), 'rb').read() for n in os.listdir(bdir)}
    with pytest.raises(backup.BackupError):
        backup.stage_restore(A.CFG, dict(files, **{'demo_a.db': b'not sqlite'}))
    big = backup.SQLITE_HEADER + b'0' * (A.CFG.RESTORE_MAX_MB * 1024 * 1024 + 1)
    with pytest.raises(backup.BackupError):
        backup.stage_restore(A.CFG, dict(files, **{'demo_a.db': big}))
    tampered = dict(files); tampered['demo_a.db'] = files['demo_a.db'][:-1] + b'\x01'
    with pytest.raises(backup.BackupError) as ei:
        backup.stage_restore(A.CFG, tampered)
    assert 'checksum' in ei.value.message
    # a valid stage with a stale hot journal and an injected rename failure
    backup.stage_restore(A.CFG, files)
    open(os.path.join(DATA, 'demo_a.db-journal'), 'wb').write(b'stale')
    sums = {n: sha(os.path.join(DATA, n)) for n in ('demo_a.db', 'demo_b.db', 'master.db')}
    os.environ['MPCP_TEST_FAULT_RESTORE_AT'] = '2'
    try:
        res = backup.apply_pending_restore(A.CFG)
    finally:
        os.environ.pop('MPCP_TEST_FAULT_RESTORE_AT')
    assert res['status'] == 'restore_failed'
    assert {n: sha(os.path.join(DATA, n)) for n in sums} == sums
    assert os.path.exists(os.path.join(res['folder'], 'error.txt'))
    assert backup.apply_pending_restore(A.CFG) is None  # never retried silently


def test_staged_restore_success_via_api(admin):
    b = backup.create_backup(A.CFG, 'manual')
    bdir = os.path.join(A.CFG.BACKUP_DIR, b['id'])
    data = {'files': [(io.BytesIO(open(os.path.join(bdir, n), 'rb').read()), n) for n in os.listdir(bdir)]}
    r = admin.c.post('/api/admin/restore-stage', data=data, headers={'X-CSRF-Token': admin.csrf},
                     content_type='multipart/form-data')
    assert r.status_code == 200, r.get_json()
    assert backup.apply_pending_restore(A.CFG)['status'] == 'restored'


# ── 0.11 health ─────────────────────────────────────────────────────────────
def test_health_master_only_and_no_secret(admin, staffa):
    assert staffa.get('/api/health').status_code == 403
    r = admin.get('/api/health')
    j = r.get_json()
    assert r.status_code == 200 and j['secret_key_source'] in ('file', 'environment')
    key = open(os.path.join(DATA, 'secret.key')).read().strip() if os.path.exists(os.path.join(DATA, 'secret.key')) else 'x' * 64
    assert key not in r.get_data(as_text=True)
    assert j['databases']['demo_a.db']['migration_version'] == LATEST_DEPT_MIGRATION
    assert j['databases']['demo_a.db']['schema_diff'] == []


# ── 0.13 tools contract ─────────────────────────────────────────────────────
def _tool(*args, stdin=None):
    return subprocess.run([sys.executable, os.path.join(ROOT, 'tools', args[0])] + list(args[1:]) + ['--data-dir', DATA],
                          capture_output=True, text=True, input=stdin, stdin=None if stdin is not None else subprocess.DEVNULL)


def test_tools_exit_codes(env):
    assert _tool('restore.py').returncode == 2                       # usage error
    b = backup.create_backup(A.CFG, 'manual')
    r = _tool('restore.py', b['id'])                                 # destructive, no --yes, stdin closed
    assert r.returncode == 2 and '--yes' in r.stderr  # never prompts
    assert _tool('restore.py', b['id'], '--dry-run').returncode == 0
    assert _tool('backup.py', '--json').returncode == 0
    assert json.loads(_tool('migrate.py', '--status', '--json').stdout)['master.db']['pending'] == []
    assert _tool('unlock_user.py', 'nobody').returncode == 1
    assert _tool('unlock_user.py', 'staffa').returncode == 0
    assert _tool('seed_demo.py').returncode == 1                     # refuses a non-empty data dir
    assert _tool('rescore.py').returncode == 2                       # usage: no mode chosen
    assert _tool('rescore.py', '--apply').returncode == 2             # destructive, no --yes
    assert _tool('create_admin.py', '--username', 'boss', '--password-stdin', stdin='short\n').returncode == 1
    assert _tool('create_admin.py', '--username', 'boss', '--password-stdin', stdin='A-Long-Password-1\n').returncode == 0


def test_migrate_dry_run_does_not_touch_originals(env, tmp_path):
    sums = {n: sha(os.path.join(DATA, n)) for n in ('master.db', 'demo_a.db')}
    r = _tool('migrate.py', '--dry-run', str(tmp_path / 'copies'))
    assert r.returncode == 0, r.stderr
    assert {n: sha(os.path.join(DATA, n)) for n in sums} == sums


def test_error_codes_documented():
    doc = open(os.path.join(ROOT, 'docs', 'errors.md'), encoding='utf-8').read()
    missing = [c for c in errors.STATUS if f'## {c}' not in doc]
    assert not missing, missing


def _pins(path):
    """name -> pinned version, from a requirements file or a hashed lock."""
    out = {}
    for line in open(os.path.join(ROOT, path), encoding='utf-8'):
        line = line.strip().rstrip('\\').strip()
        if not line or line.startswith(('#', '-', '--')):
            continue
        name, _, version = line.partition('==')
        if version:
            out[name.strip().lower().replace('_', '-')] = version.strip()
    return out


@pytest.mark.parametrize('src,lock', [('requirements.txt', 'requirements.lock'),
                                      ('requirements-dev.txt', 'requirements-dev.lock')])
def test_the_hashed_lock_covers_every_requirement(src, lock):
    """N8/OD-I8: the lock is what Docker and CI install, so a dependency added to
    requirements.txt without regenerating it would be installed by nobody and
    noticed by no one. Regenerate with tools/mklock.py; the lock's header says how."""
    want, got = _pins(src), _pins(lock)
    missing = {n: v for n, v in want.items() if n not in got}
    assert not missing, f'{lock} does not pin {sorted(missing)} - regenerate it'
    differs = {n: (v, got[n]) for n, v in want.items() if n in got and got[n] != v}
    assert not differs, f'{lock} pins a different version: {differs}'


@pytest.mark.parametrize('lock', ['requirements.lock', 'requirements-dev.lock'])
def test_every_locked_package_carries_a_hash(lock):
    """--require-hashes refuses the whole file if one pin has none, so an unhashed
    entry would break every install rather than quietly weaken one."""
    pinned, hashes = None, {}
    for line in open(os.path.join(ROOT, lock), encoding='utf-8'):
        line = line.strip()
        if line.startswith('--hash=sha256:'):
            hashes[pinned] = hashes.get(pinned, 0) + 1
        elif '==' in line and not line.startswith('#'):
            pinned = line.split('==')[0].strip()
            hashes.setdefault(pinned, 0)
    assert hashes, f'{lock} pins nothing'
    assert all(hashes.values()), \
        f'no hash for {sorted(n for n, c in hashes.items() if not c)} in {lock}'
