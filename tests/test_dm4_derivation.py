"""DM-4: monthly results derived from dataset records (plan G: T1, T4, T22-T26, T30, T31, T34, T35,
T46, T47, T51-T53; C.10 E7, E8, E15, E17, E18). Synthetic demo data only (conftest)."""
import ast
import datetime
import io
import os
import re

import pytest

from conftest import ROOT, dept_db, login, master_db
from services import calendar_service as cal

HDR = 'Company,Doc_No,Doc_Line,CP_Ref,Emp_Code,Event_Date,Branch_Code,Sector_Code,Status,Raw_Status,Window_From,Window_To'
TODAY = cal.today()
_B = cal.month_bounds(TODAY['fy'])[TODAY['month_no'] - 1]
CUR_FIRST = datetime.date.fromisoformat(_B[1])
CUR = datetime.date.today().isoformat()                       # current BS month: never a reviewed month
PREV = (CUR_FIRST - datetime.timedelta(days=1)).isoformat()   # previous BS month: not reviewed (lag 1)
OLD = (CUR_FIRST - datetime.timedelta(days=75)).isoformat()   # two or more months back: reviewed (OD-DM14)
WIN = f'{(CUR_FIRST - datetime.timedelta(days=100)).isoformat()},{(datetime.date.today() + datetime.timedelta(days=5)).isoformat()}'


def row(doc, day=CUR, status='C', emp='A-002', cp='A-CP-1', line='1'):
    return f'STPL,{doc},{line},{cp},{emp},{day},BIR,WhBAT,{status},{status},{WIN}'


def csv_of(*rows):
    return (HDR + '\n' + '\n'.join(rows) + '\n').encode()


def pkey(day):
    c = cal.ad_to_bs(day)
    return cal.period_key(c['fy'], c['bs_month'])


@pytest.fixture
def ds(env):
    db = dept_db('demo_a')
    db.execute("INSERT INTO locations(id,code,name,type) VALUES('L1','BIR','Birgunj','Office')")
    db.execute("INSERT INTO sectors(id,code,name) VALUES('S1','WhBAT','Warehouse Battery')")
    db.commit()
    return login('heada')


def make_dataset(h, cps=('A-CP-1',)):
    r = h.post('/api/datasets', json={'code': 'T_GDR', 'name': 'Test', 'companies': ['STPL'], 'cps': list(cps)})
    assert r.status_code == 200, r.get_json()
    return r.get_json()


def preview(client, data, mode='upsert'):
    return client.c.post('/api/imports/preview', data={'kind': 'dataset/T_GDR', 'mode': mode,
                                                       'file': (io.BytesIO(data), 'f.csv')},
                         headers={'X-CSRF-Token': client.csrf}, content_type='multipart/form-data')


def imp(client, data, mode='upsert', **commit_body):
    p = preview(client, data, mode)
    assert p.status_code == 200, p.get_json()
    c = client.post(f"/api/imports/{p.get_json()['id']}/commit", json=commit_body)
    assert c.status_code == 200, c.get_json()
    return p.get_json(), c.get_json()


def perf(emp='A2', cp='cpA1', day=CUR):
    r = dept_db('demo_a').execute('SELECT * FROM perf WHERE emp_id=? AND cp_id=? AND period_key=?',
                                  (emp, cp, pkey(day))).fetchone()
    return dict(r) if r else None


def test_derived_result_equals_hand_count_with_the_95_rule(ds):
    h = ds
    make_dataset(h)
    rows = [row(f'G{i}', status='C') for i in range(19)] + [row('G19', status='NC'), row('G20', status='PENDING')]
    p, c = imp(h, csv_of(*rows))
    assert p['summary']['effect']['changes'] == 1          # the preview showed the effect before writing
    r = perf()
    assert (r['total'], r['compliant'], r['status']) == (20, 19, 'C')          # 95.0 % -> C (OD-DM5 a)
    assert (r['actual_val'], r['target_val'], r['unit'], r['source']) == (95.0, 95.0, '%', 'dataset:T_GDR')
    imp(h, csv_of(*(rows[:18] + [row('G18', status='NC'), row('G19', status='NC'), rows[20]])))
    r = perf()
    assert (r['total'], r['compliant'], r['status']) == (20, 18, 'NC')         # 90 % -> NC
    assert dept_db('demo_a').execute("SELECT record_count FROM perf_cache WHERE fy=?",
                                     (TODAY['fy'],)).fetchone()[0] == 1


def test_moved_record_rederives_both_keys_and_zero_rows_are_removed(ds):
    h = ds
    make_dataset(h)
    imp(h, csv_of(row('G1'), row('G2')))
    assert perf()['total'] == 2
    _, c = imp(h, csv_of(row('G1'), row('G2', day=PREV, emp='A-003')))       # G2 moves month and employee
    assert perf()['total'] == 1 and perf(emp='A3', day=PREV)['total'] == 1
    _, c2 = imp(h, csv_of(row('G1', day=PREV, emp='A-003'), row('G2', day=PREV, emp='A-003')))
    assert perf() is None                                                       # T31: zero counted -> removed
    assert perf(emp='A3', day=PREV)['total'] == 2
    u = h.post(f"/api/imports/{c2['id']}/undo", json={'reason': 'test'})
    assert u.status_code == 200
    assert perf()['total'] == 1 and perf(emp='A3', day=PREV)['total'] == 1     # undo restores the derived rows


def test_manual_rows_are_never_overwritten(ds):
    h = ds
    r = h.post('/api/perf/quick', json={'date': CUR, 'emp_code': 'A-002', 'cp_ref': 'A-CP-1', 'total': 7,
                                        'compliant': 7, 'actual_val': 100})
    assert r.status_code == 200
    make_dataset(h)
    p, c = imp(h, csv_of(row('G1', status='NC')))
    assert p['summary']['effect']['conflicts'] == 1
    m = perf()
    assert m['total'] == 7 and m['source'] == 'manual'                         # T23: untouched
    conflicts = h.get('/api/datasets/conflicts').get_json()
    assert len(conflicts) == 1 and conflicts[0]['state'] == 'open'
    cid, cbatch = conflicts[0]['id'], conflicts[0]['created_batch']
    assert h.post(f'/api/datasets/conflicts/{cid}/resolve', json={'action': 'keep_manual', 'reason': 'audited'}).status_code == 200
    imp(h, csv_of(row('G1', status='NC'), row('G2', status='C')))
    assert perf()['total'] == 7                                                  # Keep manual holds later batches
    assert h.post(f'/api/datasets/conflicts/{cid}/release', json={'reason': 'reconsidered'}).status_code == 200
    assert h.post('/api/datasets/conflicts/resolve_bulk',
                  json={'action': 'replace', 'reason': 'use the report'}).status_code == 400  # one batch at a time
    r = h.post('/api/datasets/conflicts/resolve_bulk',
               json={'batch_id': cbatch, 'action': 'replace', 'reason': 'use the report'})
    assert r.get_json()['resolved'] == 1
    m = perf()
    assert (m['total'], m['compliant'], m['source']) == (2, 1, 'dataset:T_GDR')
    assert master_db().execute("SELECT COUNT(*) FROM audit_log WHERE action='DATASET_CONFLICT_REPLACE'").fetchone()[0] == 1


def test_guard_blocks_every_manual_write_to_a_dataset_cp(ds):
    h = ds
    d = make_dataset(h)
    imp(h, csv_of(row('G1')))
    pid = perf()['id']
    q = h.post('/api/perf/quick', json={'date': CUR, 'emp_code': 'A-002', 'cp_ref': 'A-CP-1', 'total': 1, 'compliant': 1})
    assert q.status_code == 409 and q.get_json()['code'] == 'dataset_fed_cp'
    assert h.put(f'/api/perf/{pid}', json={'total': 3, 'compliant': 3}).get_json()['code'] == 'dataset_fed_cp'
    assert h.delete(f'/api/perf/{pid}').get_json()['code'] == 'dataset_fed_cp'
    r = h.post('/api/perf/bulk_delete', json={'fy': TODAY['fy']})
    assert r.status_code == 409 and r.get_json()['details']['datasets'] == ['T_GDR']
    adm = login('admin_demo', dept='demo_a')
    r = adm.post('/api/perf/bulk_delete_fy', json={'fy': TODAY['fy'], 'confirm': TODAY['fy']})
    assert r.status_code == 409 and r.get_json()['code'] == 'dataset_fed_cp'       # E18
    csv = f'date,emp_code,cp_ref,total,compliant\n{CUR},A-002,A-CP-1,1,1\n'
    r = h.c.post('/api/perf/import_simple', data={'file': (io.BytesIO(csv.encode()), 's.csv')},
                 headers={'X-CSRF-Token': h.csrf}, content_type='multipart/form-data').get_json()
    assert r['rejected'] == 1 and 'dataset' in r['rows'][0]['reason']
    # deactivating the dataset releases its CPs; a hand edit then marks the row manual (E15)
    assert h.post(f"/api/datasets/{d['id']}/deactivate", json={'reason': 'stop'}).status_code == 200
    assert h.put(f'/api/perf/{pid}', json={'total': 3, 'compliant': 3}).status_code == 200
    assert perf()['source'] == 'manual'


def test_reviewed_months_wait_for_a_tick(ds):
    h = ds
    d = make_dataset(h)
    p, c = imp(h, csv_of(row('G1', day=OLD)))
    assert p['summary']['effect']['held'] == 1 and p['summary']['effect']['months_held'] == [pkey(OLD)]
    assert perf(day=OLD) is None                                               # held: no result yet
    held = h.get(f"/api/datasets/{d['id']}/held").get_json()
    assert [x['period_key'] for x in held] == [pkey(OLD)]
    moda = login('moda')
    p2 = preview(moda, csv_of(row('G1', day=OLD), row('G2', day=OLD))).get_json()
    assert moda.put(f"/api/imports/{p2['id']}/decisions",
                    json={'decisions': [{'record_key': pkey(OLD), 'kind': 'reviewed_month'}]}).status_code == 403
    h.put(f"/api/imports/{p2['id']}/decisions", json={'decisions': [{'record_key': pkey(OLD), 'kind': 'reviewed_month'}]})
    assert h.post(f"/api/imports/{p2['id']}/commit", json={}).status_code == 200
    assert perf(day=OLD)['total'] == 2
    imp(h, csv_of(row('G1', day=OLD), row('G2', day=OLD), row('G3', day=OLD)))
    assert perf(day=OLD)['total'] == 2                                         # held again (no tick)
    r = h.post(f"/api/datasets/{d['id']}/held_months/rederive", json={'reason': 'month reviewed again'})
    assert r.status_code == 200 and perf(day=OLD)['total'] == 3
    assert h.get(f"/api/datasets/{d['id']}/held").get_json() == []


def test_full_replacement_needs_confirmation_and_backs_up(ds):
    h = ds
    make_dataset(h)
    imp(h, csv_of(row('G1'), row('G2'), row('G3')))
    moda = login('moda')
    assert preview(moda, csv_of(row('G1')), mode='full_replace').status_code == 403   # perf.delete only
    p = preview(h, csv_of(row('G1')), mode='full_replace').get_json()
    assert p['counts']['deactivated'] == 2
    r = h.post(f"/api/imports/{p['id']}/commit", json={'confirm': 'wrong', 'reason': 'x'})
    assert r.status_code == 400 and r.get_json()['code'] == 'confirm_mismatch'
    expected = r.get_json()['details']['expected']
    c = h.post(f"/api/imports/{p['id']}/commit", json={'confirm': expected, 'reason': 'replace April'}).get_json()
    assert c['status'] == 'committed' and c['backup_id']
    assert perf()['total'] == 1
    recs = dept_db('demo_a').execute('SELECT COUNT(*) FROM ds_records WHERE deactivated_at IS NOT NULL').fetchone()[0]
    assert recs == 2                                                            # deactivated, never deleted
    assert h.post(f"/api/imports/{c['id']}/undo", json={'reason': 'wrong file'}).status_code == 200
    assert perf()['total'] == 3


def test_drill_through_lists_every_record_and_respects_staff(ds):
    h = ds
    make_dataset(h)
    imp(h, csv_of(row('G1', status='C'), row('G2', status='NC'), row('G3', status='PENDING'),
                  row('G4', status='C', emp='A-003')))
    pid = perf()['id']
    j = h.get(f'/api/datasets/records?perf_id={pid}').get_json()
    assert len(j['records']) == 3 and j['counted'] == 2 == j['total'] and j['matches'] is True
    assert j['records'][0]['status'] == 'NC'                                    # NC first
    assert sum(r['counted'] for r in j['records']) == 2                     # PENDING shown, not counted
    text = h.get(f'/api/datasets/records.csv?perf_id={pid}').get_data(as_text=True)
    assert 'record_key,event_date' in text
    staff = login('staffa')                                                      # linked to A-002
    assert staff.get(f'/api/datasets/records?perf_id={pid}').status_code == 200
    other = perf(emp='A3')['id']
    assert staff.get(f'/api/datasets/records?perf_id={other}').status_code == 403


def test_ownership_backdating(ds):
    h = ds
    db = dept_db('demo_a')
    db.execute("UPDATE cp_assignments SET valid_from='2026-11-01' WHERE cp_id='cpA1' AND emp_id='A2'")
    db.commit()
    make_dataset(h)
    p = preview(h, csv_of(row('G1', day=PREV))).get_json()
    if PREV < '2026-11-01':
        assert p['counts']['rejected'] == 1
    r = h.post('/api/cps/cpA1/owners/A-002/valid_from', json={'valid_from': '2025-01-01', 'reason': 'owner since 2025'})
    assert r.status_code == 200
    assert preview(h, csv_of(row('G1', day=PREV))).get_json()['counts']['rejected'] == 0
    r = h.post('/api/cps/cpA1/owners/A-002/valid_from', json={'valid_from': '2026-12-01', 'reason': 'x'})
    assert r.status_code == 400                                                  # only earlier


ALLOWED_PERF_WRITERS = {
    ('app.py', '_whole_fy_delete'), ('app.py', 'perf_record'), ('app.py', 'perf_bulk_delete'),
    ('services/submission_service.py', '_upsert_perf'),
    ('services/derivation.py', 'derive'), ('services/derivation.py', '_write'),
    ('services/derivation.py', 'resolve_conflict'),
    # Phase 3: writes only the wf_* columns, never a value, so OD-DM7 does not
    # apply — reviewing a failure a dataset produced is exactly what should
    # happen. test_phase3 asserts it touches no value column, which is what
    # makes this exemption safe rather than convenient.
    ('services/workflow_service.py', 'apply'),
}
WRITE_RE = re.compile(r'\b(INSERT\s+(OR\s+\w+\s+)?INTO|UPDATE|DELETE\s+FROM)\s+(main\.)?perf\b(?!_)', re.I)


def test_every_perf_writer_is_guarded():
    """C.10 E17: a new INSERT/UPDATE/DELETE on perf outside this list fails the build,
    so no writer can skip assert_not_dataset_fed."""
    found = set()
    files = ['app.py'] + [f'services/{f}' for f in os.listdir(os.path.join(ROOT, 'services')) if f.endswith('.py')]
    for rel in files:
        tree = ast.parse(open(os.path.join(ROOT, rel), encoding='utf-8').read())
        for fn in ast.walk(tree):
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for node in ast.walk(fn):
                if isinstance(node, ast.Constant) and isinstance(node.value, str) and WRITE_RE.search(node.value):
                    found.add((rel, fn.name))
    assert found - ALLOWED_PERF_WRITERS == set(), found - ALLOWED_PERF_WRITERS
