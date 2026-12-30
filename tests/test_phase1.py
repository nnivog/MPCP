"""Phase 1 gate tests (checkpoints 1a and 1b)."""
import datetime
import os
import re
import shutil
import sqlite3
import subprocess
import threading
import uuid

import pytest

from conftest import A, DATA, ROOT, Client, dept_db, login, master_db
from database import core
from services import audit_service, calendar_service as cal, permission_service as perm
from services import assignment_service as asg


def quick(c, emp='A-002', cp='A-CP-1', total=10, comp=10, date='2026-11-10', key=None, **extra):
    body = dict(date=date, emp_code=emp, cp_ref=cp, total=total, compliant=comp, **extra)
    return c.post('/api/perf/quick', json=body, key=key)


# ── route policy (1.6) ───────────────────────────────────────────────────────
def test_every_route_has_a_policy():
    eps = {r.endpoint for r in A.app.url_map.iter_rules()}
    assert not sorted(eps - set(perm.POLICY)), sorted(eps - set(perm.POLICY))


def test_every_accepted_method_has_a_policy():
    """A method added to a route must be added to its policy: an unlisted method is denied."""
    missing = [(r.endpoint, m) for r in A.app.url_map.iter_rules()
               for m in sorted(set(r.methods) - {'HEAD', 'OPTIONS'})
               if perm.required_for(r.endpoint, m) == perm.METHOD_NOT_IN_POLICY]
    assert not missing, missing


def test_login_only_routes_are_read_only_or_self_scoped():
    for r in A.app.url_map.iter_rules():
        if perm.POLICY.get(r.endpoint) == perm.LOGIN_ONLY:
            mut = set(r.methods) - {'GET', 'HEAD', 'OPTIONS'}
            assert not mut or r.endpoint in perm.SELF_SCOPED_MUTATIONS, r.endpoint


def test_index_has_no_bare_fetch():
    src = open(os.path.join(ROOT, 'index.html'), encoding='utf-8').read()
    bare = re.findall(r'(?<![\w.$])fetch\(', src)
    assert bare == []
    assert src.count('window.fetch(') == 2  # only inside apiFetch (request + one 503 retry)


def test_inline_handler_arguments_survive_quotes_and_angle_brackets(tmp_path):
    """jsq(): a record key or sector name with a quote must reach the handler unchanged."""
    node = shutil.which('node')
    if not node:
        pytest.skip('node is not installed')
    src = open(os.path.join(ROOT, 'index.html'), encoding='utf-8').read()
    defs = re.findall(r'^const (?:esc|jsq) = .*$', src, re.M)
    assert len(defs) == 2, defs
    js = tmp_path / 'jsq.js'
    js.write_text('\n'.join(defs) + r"""
const key = process.argv[2]
const attr = 'onclick="msDecide(' + jsq(key) + ')"'
const value = attr.slice('onclick="'.length, -1)          // what the browser reads from the attribute
  .replace(/&quot;/g, '"').replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&amp;/g, '&')
let got = null
const msDecide = v => { got = v }
eval(value)
if (got !== key) { console.error(JSON.stringify({got, key})); process.exit(1) }
""", encoding='utf-8')
    key = 'O\'BRIEN "X" <b>&amp; \\ end'
    r = subprocess.run([node, str(js), key], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr or r.stdout


def test_no_replace_or_ignore_on_perf():
    src = open(os.path.join(ROOT, 'app.py'), encoding='utf-8').read()
    assert not re.search(r'INSERT OR (REPLACE|IGNORE) INTO perf\b', src)
    assert not re.search(r'INSERT OR REPLACE INTO (mps|cps|employees)\b', src)


# ── AUTHZ ────────────────────────────────────────────────────────────────────
def test_authz_staff_cannot_edit_master_data_or_delete(staffa):
    assert staffa.post('/api/mps', json={'ref': 'Z', 'title': 'z'}).status_code == 403
    assert staffa.delete('/api/cps/cpA1').status_code == 403
    assert staffa.post('/api/perf/bulk_delete', json={'fy': '2083-84'}).status_code == 403
    assert staffa.post('/api/cache/2083-84/lock', json={'reason': 'x'}).status_code == 403
    r = staffa.post('/api/employees/A2/photo', json={'photo': 'data:x'})  # own photo allowed
    assert r.status_code == 200
    assert staffa.post('/api/employees/A3/photo', json={'photo': 'data:x'}).status_code == 403


def test_authz_perf_delete_paths_need_capability(env, staffa):
    adm = login('heada')
    pid = quick(adm).get_json()['id']
    assert staffa.delete(f'/api/perf/{pid}').status_code == 403
    assert staffa.post('/api/perf/bulk_delete', json={'fy': '2083-84'}).status_code == 403
    assert staffa.post('/api/perf/bulk_delete_fy', json={'fy': '2083-84', 'confirm': '2083-84'}).status_code == 403
    assert adm.delete(f'/api/perf/{pid}', json={'reason': 'test'}).status_code == 200
    m = master_db()
    row = m.execute("SELECT old_value FROM audit_log WHERE action='PERF_DELETE' AND target_id=?", (pid,)).fetchone()
    assert row and '"total": 10' in row[0]


def test_authz_escalation_rules(heada):
    r = heada.post('/api/users', json={'username': 'evil', 'password': 'Long-Password-9', 'full_name': 'E',
                                       'role': 'master_admin'})
    assert r.status_code == 403
    assert heada.put('/api/users/u_admin', json={'password': 'Hijack-Password-1'}).status_code == 403
    assert heada.put('/api/users/u_headb', json={'full_name': 'x'}).status_code == 403
    r = heada.post('/api/users', json={'username': 'newstaff', 'password': 'Long-Password-9', 'full_name': 'N',
                                       'role': 'user', 'dept_code': 'demo_b'})
    assert r.status_code == 200
    m = master_db()
    assert m.execute("SELECT dept_code FROM users WHERE username='newstaff'").fetchone()[0] == 'demo_a'


def test_department_isolation(env):
    a, b = login('heada'), login('headb')
    a_ids = {e['id'] for e in a.get('/api/employees').get_json()}
    assert a_ids == {'A1', 'A2', 'A3'}
    assert {e['id'] for e in a.get('/api/employees?dept=demo_b').get_json()} == a_ids  # ?dept= ignored
    assert a.put('/api/employees/B2', json={'name': 'x'}).status_code == 404
    assert a.delete('/api/cps/cpB1').status_code == 200 and {c['id'] for c in b.get('/api/cps').get_json()} >= {'cpB1'}
    adm = login('admin_demo', dept='demo_a')
    assert {e['id'] for e in adm.get('/api/employees').get_json()} == a_ids
    adm.post('/api/auth/switch_dept', json={'dept_code': 'demo_b'})
    assert {e['id'] for e in adm.get('/api/employees').get_json()} == {'B1', 'B2', 'B3'}


def test_staff_read_scope(env):
    adm = login('heada')
    quick(adm, emp='A-002'); quick(adm, emp='A-003')
    s = login('staffa')
    rows = s.get('/api/perf').get_json()
    assert rows and {r['emp_code'] for r in rows} == {'A-002'}
    summ = s.get('/api/analytics/summary').get_json()
    # by_emp is keyed {fy: {emp_code: figures}} since Phase 2b. A staff report must
    # not name a colleague, not even through a month they failed to submit (OD6).
    seen = {code for per_fy in summ['by_emp'].values() for code in per_fy}
    assert seen == {'A-002'}
    export = s.get('/api/perf/export').get_data(as_text=True)
    assert 'A-003' not in export


def test_reused_emp_code_does_not_widen_scope(env):
    adm = login('heada')
    quick(adm, emp='A-002')
    assert adm.delete('/api/employees/A2').status_code == 200
    assert adm.post('/api/employees', json={'name': 'Newcomer', 'emp_code': 'A-002'}).status_code == 200
    s = login('staffa')  # still linked to employee id A2, not to the code
    rows = s.get('/api/perf').get_json()
    assert all(r['emp_id'] == 'A2' for r in rows)


# ── calendar (1.7) ──────────────────────────────────────────────────────────
@pytest.mark.parametrize('fy', ['2081-82', '2082-83', '2083-84'])
def test_cal_month_boundaries(fy):
    bounds = cal.month_bounds(fy)
    assert len(bounds) == 12
    for month, first, last in bounds:
        for d in (first, last):
            c = cal.ad_to_bs(d)
            assert (c['fy'], c['bs_month']) == (fy, month)
        prev = (datetime.date.fromisoformat(first) - datetime.timedelta(days=1)).isoformat()
        assert cal.ad_to_bs(prev)['bs_month'] != month


@pytest.mark.parametrize('day', [f'{y}-07-{d}' for y in (2024, 2025, 2026, 2027) for d in (14, 15, 16, 17)])
def test_cal_july_fy_change(day):
    c = cal.ad_to_bs(day)
    assert c['bs_month'] in ('Ashadh', 'Shrawan')
    y = int(c['bs_date'][:4])
    assert c['fy'] == cal.fy_label(y if c['bs_month'] == 'Shrawan' else y - 1)


def test_cal_out_of_range_rejected(admin):
    lo, hi = cal.supported_range()
    before = (datetime.date.fromisoformat(lo) - datetime.timedelta(days=1)).isoformat()
    after = (datetime.date.fromisoformat(hi) + datetime.timedelta(days=1)).isoformat()
    for d in (before, after):
        with pytest.raises(Exception) as ei:
            cal.ad_to_bs(d)
        assert ei.value.code == 'date_out_of_range'
    cal.ad_to_bs(lo); cal.ad_to_bs(hi)
    r = quick(admin, date=after)
    assert r.status_code == 400 and r.get_json()['code'] == 'date_out_of_range'


def test_date_fy_mismatch(admin):
    r = quick(admin, fy='2082-83')
    assert r.status_code == 400 and r.get_json()['code'] == 'date_fy_mismatch'


# ── FY lock (1.8, LOCK-01/02) ───────────────────────────────────────────────
def test_lock_blocks_every_write_path(env):
    adm = login('admin_demo', dept='demo_a')
    pid = quick(adm).get_json()['id']
    assert adm.post('/api/cache/2083-84/lock', json={'reason': ''}).status_code == 400
    assert adm.post('/api/cache/2083-84/lock', json={'reason': 'year end', 'locked': True}).get_json()['locked']
    paths = [
        lambda: quick(adm),
        lambda: adm.post('/api/perf', json={'emp_code': 'A-002', 'cp_ref': 'A-CP-1', 'fy': '2083-84', 'bs_month': 'Kartik', 'total': 1, 'compliant': 1}),
        lambda: adm.put(f'/api/perf/{pid}', json={'total': 5, 'compliant': 5}),
        lambda: adm.delete(f'/api/perf/{pid}'),
        lambda: adm.post('/api/perf/bulk_delete', json={'fy': '2083-84'}),
        lambda: adm.post('/api/perf/bulk_delete_fy', json={'fy': '2083-84', 'confirm': '2083-84'}),
        lambda: adm.post('/api/cache/2083-84/clear', json={'confirm': '2083-84'}),
        lambda: adm.delete('/api/cache/2083-84', json={'confirm': '2083-84'}),
    ]
    for f in paths:
        r = f()
        assert r.status_code == 403 and r.get_json()['code'] == 'fy_locked', r.get_json()
    j = quick(adm).get_json()
    assert 'year end' in j['detail']
    import io
    csv = 'date,emp_code,cp_ref,total,compliant\n2026-11-10,A-002,A-CP-1,5,5\n'
    r = adm.c.post('/api/perf/import_simple', data={'file': (io.BytesIO(csv.encode()), 'x.csv')},
                   headers={'X-CSRF-Token': adm.csrf}, content_type='multipart/form-data')
    assert r.get_json()['rejected'] == 1 and 'locked' in r.get_json()['rows'][0]['reason']


def test_whole_fy_delete_rules(env):
    adm = login('admin_demo', dept='demo_a')
    quick(adm)
    r = adm.post('/api/cache/2083-84/clear', json={'confirm': 'wrong'})
    assert r.status_code == 400 and r.get_json()['code'] == 'confirm_mismatch'
    r = adm.post('/api/cache/2083-84/clear', json={'confirm': '2083-84'})
    assert r.status_code == 200 and r.get_json()['deleted'] == 1 and r.get_json()['backup_id']
    m = master_db()
    assert m.execute("SELECT COUNT(*) FROM audit_log WHERE action='FY_DELETE'").fetchone()[0] == 1


# ── 1.9 race-free submissions ───────────────────────────────────────────────
def test_add_mode_accumulates_and_replace_needs_perf_edit(env):
    s = login('staffa')
    r1 = quick(s, total=10, comp=8, notes='first').get_json()
    r2 = quick(s, total=10, comp=10, notes='second').get_json()
    assert r2['total'] == 20 and r2['compliant'] == 18 and r2['accumulated'] and r2['id'] == r1['id']
    assert 'first' in r2['notes'] and 'second' in r2['notes']
    r = quick(s, total=5, comp=5, overwrite=True, reason='fix')
    assert r.status_code == 403 and r.get_json()['code'] == 'forbidden_capability'
    r = quick(s, status_override='C')
    assert r.status_code == 400 and r.get_json()['code'] == 'override_requires_replace'
    h = login('heada')
    r = quick(h, total=5, comp=5, overwrite=True, reason='typo')
    assert r.status_code == 200 and r.get_json()['total'] == 5
    m = master_db()
    row = m.execute("SELECT old_value, new_value, reason FROM audit_log WHERE action='PERF_REPLACE'").fetchone()
    assert '"total": 20' in row[0] and '"total": 5' in row[1] and row[2] == 'typo'
    r = quick(h, total=5, comp=0, overwrite=True, status_override='NA', reason='n/a month')
    assert r.get_json()['status'] == 'NA'


def test_staff_ownership_and_link(env):
    s = login('staffa')
    assert quick(s, emp='A-003').get_json()['code'] == 'not_owner'
    r = quick(s, cp='A-CP-2')
    assert r.status_code == 200  # owner of A-CP-2
    m = master_db(); m.execute("UPDATE users SET employee_id=NULL, emp_code='' WHERE username='staffa2'"); m.commit(); m.close()
    s2 = login('staffa2')
    assert quick(s2, emp='A-003').get_json()['code'] == 'not_linked'


def test_admin_without_link_can_enter(admin):
    r = quick(admin, emp='A-003')
    assert r.status_code == 200


def test_closed_and_deleted_cp_reject(env):
    h = login('heada')
    h.post('/api/mpcp/set_status', json={'kind': 'cp', 'id': 'cpA1', 'status': 'closed'})
    assert quick(h).get_json()['code'] == 'cp_closed'
    h.post('/api/mpcp/set_status', json={'kind': 'cp', 'id': 'cpA1', 'status': 'active'})
    h.delete('/api/cps/cpA1')
    assert quick(h).get_json()['code'] == 'cp_deleted'


def test_idempotency_replay_and_reuse(env):
    s = login('staffa')
    k = str(uuid.uuid4())
    a = quick(s, key=k).get_json(); b = quick(s, key=k).get_json()
    assert a['total'] == 10 and b['total'] == 10 and b.get('replayed')
    r = quick(s, key=k, total=3, comp=3)
    assert r.status_code == 422 and r.get_json()['code'] == 'idempotency_key_reused'
    db = dept_db('demo_a')
    assert db.execute('SELECT total FROM perf').fetchone()[0] == 10


def _serve():
    from werkzeug.serving import make_server
    srv = make_server('127.0.0.1', 0, A.app, threaded=True)
    th = threading.Thread(target=srv.serve_forever, daemon=True); th.start()
    return srv


def _http_client(srv, user, pw):
    import http.cookiejar, urllib.request, json as J
    jar = http.cookiejar.CookieJar()
    op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    base = f'http://127.0.0.1:{srv.server_port}'
    op.open(urllib.request.Request(base + '/login', data=f'username={user}&password={pw}'.encode()))
    me = J.loads(op.open(base + '/api/auth/me').read())

    def post(path, body, key=None):
        h = {'Content-Type': 'application/json', 'X-CSRF-Token': me['csrf']}
        if key: h['Idempotency-Key'] = key
        try:
            return op.open(urllib.request.Request(base + path, data=J.dumps(body).encode(), headers=h, method='POST')).status
        except urllib.error.HTTPError as e:
            return e.code
    return post


def test_conc01_twelve_concurrent_adds(env):
    srv = _serve()
    try:
        post = _http_client(srv, 'heada', 'DemoHeadA-2083')
        body = dict(date='2026-11-10', emp_code='A-002', cp_ref='A-CP-1', total=10, compliant=10)
        codes = []
        ths = [threading.Thread(target=lambda: codes.append(post('/api/perf/quick', body))) for _ in range(12)]
        [t.start() for t in ths]; [t.join() for t in ths]
        assert codes.count(200) == 12, codes
        db = dept_db('demo_a')
        rows = db.execute("SELECT total FROM perf WHERE cp_ref='A-CP-1'").fetchall()
        assert len(rows) == 1 and rows[0][0] == 120
    finally:
        srv.shutdown()


def test_parallel_same_idempotency_key_writes_once(env):
    srv = _serve()
    try:
        post = _http_client(srv, 'heada', 'DemoHeadA-2083')
        body = dict(date='2026-11-10', emp_code='A-002', cp_ref='A-CP-1', total=10, compliant=10)
        k = str(uuid.uuid4())
        ths = [threading.Thread(target=post, args=('/api/perf/quick', body, k)) for _ in range(6)]
        [t.start() for t in ths]; [t.join() for t in ths]
        assert dept_db('demo_a').execute("SELECT total FROM perf").fetchone()[0] == 10
    finally:
        srv.shutdown()


def test_busy_returns_503(env, monkeypatch):
    monkeypatch.setattr(core, 'BUSY_TIMEOUT_MS', 300)
    h = login('heada')
    blocker = sqlite3.connect(os.path.join(DATA, 'demo_a.db'), isolation_level=None)
    blocker.execute('BEGIN IMMEDIATE')
    try:
        r = quick(h)
        assert r.status_code == 503 and r.get_json()['code'] == 'busy'
    finally:
        blocker.execute('ROLLBACK'); blocker.close()


def test_cross_department_contention_returns_busy(env, monkeypatch):
    """A long write holding master.db makes a destructive delete in another
    department fail fast with busy, never hang."""
    monkeypatch.setattr(core, 'BUSY_TIMEOUT_MS', 300)
    h = login('heada')
    pid = quick(h).get_json()['id']
    blocker = sqlite3.connect(os.path.join(DATA, 'master.db'), isolation_level=None)
    blocker.execute('BEGIN IMMEDIATE')
    try:
        r = h.delete(f'/api/perf/{pid}')
        assert r.status_code == 503
    finally:
        blocker.execute('ROLLBACK'); blocker.close()
    assert dept_db('demo_a').execute('SELECT COUNT(*) FROM perf').fetchone()[0] == 1


def test_audit_failure_rolls_back_delete(env):
    h = login('heada')
    pid = quick(h).get_json()['id']
    audit_service.FAIL_NEXT = True
    r = h.delete(f'/api/perf/{pid}')
    assert r.status_code == 500 and r.get_json()['code'] == 'audit_failed'
    assert dept_db('demo_a').execute('SELECT COUNT(*) FROM perf').fetchone()[0] == 1


def test_perf_put_moves_key_and_rejects_collision(env):
    h = login('heada')
    a = quick(h).get_json()['id']
    quick(h, date='2026-10-10')  # Ashwin
    r = h.put(f'/api/perf/{a}', json={'bs_month': 'Ashwin'})
    assert r.status_code == 409 and r.get_json()['code'] == 'duplicate_key'
    assert h.put(f'/api/perf/{a}', json={'bs_month': 'Mangsir', 'reason': 'wrong month'}).status_code == 200


def test_imports_skip_existing_and_simple_reject_for_non_editor(env):
    import io
    h = login('heada')
    quick(h)
    csv = 'FY,BS_Month,Emp_Code,CP_Ref,Total,Compliant\n2083-84,Kartik,A-002,A-CP-1,50,50\n2083-84,Mangsir,A-002,A-CP-1,7,7\n'
    r = h.c.post('/api/perf/import', data={'file': (io.BytesIO(csv.encode()), 'p.csv')},
                 headers={'X-CSRF-Token': h.csrf}, content_type='multipart/form-data').get_json()
    assert r['skipped'] == 1 and r['added'] == 1
    m = login('moda')  # dept_head: perf.import but also perf.edit -> replaces
    s_csv = 'date,emp_code,cp_ref,total,compliant\n2026-11-10,A-002,A-CP-1,3,3\n'
    r = m.c.post('/api/perf/import_simple', data={'file': (io.BytesIO(s_csv.encode()), 's.csv')},
                 headers={'X-CSRF-Token': m.csrf}, content_type='multipart/form-data').get_json()
    assert r['replaced'] == 1


# ── soft deletes and history (1.3, MD-*) ─────────────────────────────────────
def test_md01_cp_delete_keeps_history_and_restore(env):
    h = login('heada')
    quick(h)
    assert h.delete('/api/cps/cpA1').status_code == 200
    db = dept_db('demo_a')
    assert db.execute("SELECT COUNT(*) FROM perf WHERE cp_id='cpA1'").fetchone()[0] == 1
    assert 'cpA1' not in {c['id'] for c in h.get('/api/cps').get_json()}
    assert 'cpA1' in {c['id'] for c in h.get('/api/cps?include_deleted=1').get_json()}
    assert h.get('/api/cps?deleted_refs=1').get_json()[0]['ref'] == 'A-CP-1'
    assert h.post('/api/cps', json={'ref': 'A-CP-1', 'title': 'reuse', 'direction': 'higher_better',
                                    'target_val': 95, 'tolerance_pct': 5}).status_code == 200  # ref reusable
    r = h.post('/api/cps/cpA1/restore', json={})
    assert r.status_code == 409  # the ref is taken by the new CP
    hard = h.delete('/api/cps/cpA2?hard=1')
    assert hard.status_code == 403  # hard delete is master_admin only


def test_md04_duplicate_ref_rejected(heada):
    r = heada.post('/api/cps', json={'ref': 'A-CP-1', 'title': 'dup'})
    assert r.status_code == 409 and 'A-CP-1 already exists' in r.get_json()['detail']


def test_restore_is_audited(env):
    h = login('heada')
    h.delete('/api/mps/mpA1')
    assert h.post('/api/mps/mpA1/restore', json={}).status_code == 200
    m = master_db()
    assert m.execute("SELECT COUNT(*) FROM audit_log WHERE action='MP_RESTORE'").fetchone()[0] == 1


def test_md02_md03_creator_publish(env):
    h = login('heada')
    # A-MP-1 already weights cpA1 60 and cpA2 40, so a third CP needs a weight that
    # keeps the MP at 100 (policy 3.4); 0 is explicit and leaves the other two alone.
    r = h.post('/api/mpcp/publish', json={'nodes': [{'kind': 'cp', 'ref': 'A-CP-9', 'text': 'new',
                                                     'parent_mp_ref': 'A-MP-1', 'direction': 'higher_better',
                                                     'target_val': 95, 'tolerance_pct': 5, 'weight': 0}]})
    j = r.get_json()
    assert r.status_code == 200 and j['created']['cps'] == 1 and not j['errors']
    cp = [c for c in h.get('/api/cps').get_json() if c['ref'] == 'A-CP-9'][0]
    assert cp['mp_id'] == 'mpA1'
    r = h.post('/api/hod/cascade_publish', json={'delegations': [{'hod_cp_ref': 'A-CP-1', 'delegate_emp_id': 'A2'}]})
    assert r.status_code == 200 and r.get_json()['created'] == 1


def test_imp03_employee_reimport_keeps_id(env):
    import io
    h = login('heada')
    csv = 'Emp_Code,Name,Role,Level\nA-002,Staff A renamed,R,3\nA-009,New Person,R,3\n'
    r = h.c.post('/api/employees/import', data={'file': (io.BytesIO(csv.encode()), 'e.csv')},
                 headers={'X-CSRF-Token': h.csrf}, content_type='multipart/form-data').get_json()
    assert r['updated'] == 1 and r['added'] == 1
    emps = {e['emp_code']: e for e in h.get('/api/employees').get_json()}
    assert emps['A-002']['id'] == 'A2' and emps['A-002']['name'] == 'Staff A renamed'
    assert 'cpA1' in emps['A-002']['cp_ids'] or 'A2' in [o for c in h.get('/api/cps').get_json() for o in c['owner_ids']]


def test_department_delete_deactivates(env):
    adm = login('admin_demo')
    r = adm.delete('/api/departments/d_demo_b')
    assert r.status_code == 200 and r.get_json()['deactivated']
    assert os.path.exists(os.path.join(DATA, 'demo_b.db'))
    c = A.app.test_client()
    assert c.post('/login', data={'username': 'headb', 'password': 'DemoHeadB-2083'}).status_code == 401


def test_layouts_keyed_by_session_user(env):
    a, b = login('heada'), login('staffa')
    a.post('/api/dashboard_layouts', json={'name': 'mine', 'user': 'staffa', 'layout': []})
    assert b.get('/api/dashboard_layouts?user=heada').get_json() == []
    assert [x['name'] for x in a.get('/api/dashboard_layouts').get_json()] == ['mine']


# ── checkpoint 1b ───────────────────────────────────────────────────────────
def test_hist01_cp_target_change_versioned(env):
    h = login('heada')
    cp = [c for c in h.get('/api/cps').get_json() if c['id'] == 'cpA1'][0]
    r = h.put('/api/cps/cpA1', json={'ref': cp['ref'], 'title': cp['title'], 'target': '90%', 'reason': 'policy change'})
    assert r.status_code == 200
    v = h.get('/api/cps/cpA1/versions').get_json()
    assert [x['version'] for x in v] == [1, 2] and v[1]['snapshot']['target'] == '90%'
    m = master_db()
    row = m.execute("SELECT old_value, new_value FROM audit_log WHERE action='CP_UPDATE'").fetchone()
    assert '95%' in row[0] and '90%' in row[1]


def test_closed_assignment_stops_submission(env):
    h = login('heada')
    cp = [c for c in h.get('/api/cps').get_json() if c['id'] == 'cpA1'][0]
    h.put('/api/cps/cpA1', json={'ref': cp['ref'], 'title': cp['title'], 'target': cp['target'],
                                 'owner_ids': ['A3']})  # A2 removed
    s = login('staffa')
    today = datetime.date.today().isoformat()
    assert quick(s, date=today).get_json()['code'] == 'not_owner'  # today: no longer an owner
    assert quick(s, date='2026-08-01').status_code == 200  # earlier period: was an owner then
    db = dept_db('demo_a')
    assert db.execute("SELECT valid_to FROM cp_assignments WHERE cp_id='cpA1' AND emp_id='A2'").fetchone()[0]


def test_transfer_moves_person_and_keeps_history(env):
    adm = login('admin_demo', dept='demo_a')
    quick(adm, emp='A-002')
    prev = adm.get('/api/employees/A2/transfer').get_json()
    assert prev['open_assignments'] >= 2 and prev['perf_rows'] == 1
    r = adm.post('/api/employees/A2/transfer', json={'target_dept': 'demo_b', 'effective_date': '2026-11-11'})
    assert r.status_code == 200, r.get_json()
    pid = r.get_json()['person_id']
    b = dept_db('demo_b')
    assert b.execute('SELECT person_id FROM employees WHERE emp_code=?', ('A-002',)).fetchone()[0] == pid
    a = dept_db('demo_a')
    assert a.execute("SELECT transferred_to FROM employees WHERE id='A2'").fetchone()[0] == 'demo_b'
    assert a.execute("SELECT COUNT(*) FROM perf WHERE emp_id='A2'").fetchone()[0] == 1
    assert a.execute("SELECT COUNT(*) FROM cp_assignments WHERE emp_id='A2' AND valid_to IS NULL").fetchone()[0] == 0


def test_transfer_failure_leaves_all_three_dbs_unchanged(env):
    adm = login('admin_demo', dept='demo_a')
    import hashlib
    files = ['demo_a.db', 'demo_b.db', 'master.db']
    sums = {f: hashlib.sha256(open(os.path.join(DATA, f), 'rb').read()).hexdigest() for f in files}
    asg.transfer.fault_after_insert = True
    try:
        r = adm.post('/api/employees/A2/transfer', json={'target_dept': 'demo_b'})
        assert r.status_code == 500
    finally:
        asg.transfer.fault_after_insert = False
    b = dept_db('demo_b')
    assert b.execute("SELECT COUNT(*) FROM employees WHERE emp_code='A-002'").fetchone()[0] == 0
    a = dept_db('demo_a')
    assert a.execute("SELECT deleted_at FROM employees WHERE id='A2'").fetchone()[0] is None
    m = master_db()
    assert m.execute("SELECT COUNT(*) FROM persons").fetchone()[0] == 0


def test_transfer_to_inactive_department_rejected(env):
    adm = login('admin_demo', dept='demo_a')
    adm.put('/api/departments/d_demo_b', json={'name': 'B', 'active': False})
    r = adm.post('/api/employees/A2/transfer', json={'target_dept': 'demo_b'})
    assert r.status_code == 409 and r.get_json()['code'] == 'department_inactive'


def test_health_reports_no_assignment_mismatch(admin):
    j = admin.get('/api/health').get_json()
    assert all(not d.get('assignment_mismatch') for d in j['databases'].values())
