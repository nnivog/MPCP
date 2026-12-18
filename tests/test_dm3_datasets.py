"""DM-3: dataset records and the import engine (plan G: T1-T8, T10, T11, T13, T16, T21,
T29, T33, T43-T45, T50; C.10 E3-E6, E13). Synthetic demo data only (conftest)."""
import io
import json
import os
import socket
import subprocess
import sys

import pytest

from conftest import DATA, ROOT, dept_db, login, master_db

HDR = 'Company,Doc_No,Doc_Line,CP_Ref,Emp_Code,Event_Date,Branch_Code,Sector_Code,Status,Raw_Status,Window_From,Window_To,Driver_Phone'
W = '2026-04-01,2026-04-30'


def row(doc, line='10000', cp='A-CP-1', emp='A-002', day='2026-04-15', status='C', raw='C', window=W,
        branch='BIR', sector='WhBAT'):
    return f'STPL,{doc},{line},{cp},{emp},{day},{branch},{sector},{status},{raw},{window},98000000'


def csv_of(*rows):
    return (HDR + '\n' + '\n'.join(rows) + '\n').encode()


@pytest.fixture
def ds(env):
    db = dept_db('demo_a')
    db.execute("INSERT INTO locations(id,code,name,type) VALUES('L1','BIR','Birgunj','Office')")
    db.execute("INSERT INTO sectors(id,code,name) VALUES('S1','WhBAT','Warehouse Battery')")
    db.commit()
    h = login('heada')
    r = h.post('/api/datasets', json={'code': 'T_GDR', 'name': 'Test GDR', 'companies': ['STPL'],
                                      'key': 'Doc_No+Doc_Line', 'cps': ['A-CP-1', 'A-CP-2'], 'window': 'columns'})
    assert r.status_code == 200, r.get_json()
    return h, r.get_json()


def preview(client, data, mode='upsert', name='f.csv', **form):
    body = {'kind': 'dataset/T_GDR', 'mode': mode, 'file': (io.BytesIO(data), name)}
    body.update(form)
    return client.c.post('/api/imports/preview', data=body, headers={'X-CSRF-Token': client.csrf},
                         content_type='multipart/form-data')


def commit(client, bid):
    return client.post(f'/api/imports/{bid}/commit', json={})


def imp(client, data, **kw):
    p = preview(client, data, **kw)
    assert p.status_code == 200, p.get_json()
    c = commit(client, p.get_json()['id'])
    assert c.status_code == 200, c.get_json()
    return p.get_json(), c.get_json()


def records():
    return {r['record_key']: dict(r) for r in dept_db('demo_a').execute('SELECT * FROM ds_records')}


def test_first_import_reupload_and_reorder(ds):
    h, d = ds
    data = csv_of(row('G1'), row('G1', cp='A-CP-2', status='PENDING', raw='C In Transit'), row('G2', emp='A-003'))
    p, c = imp(h, data)
    assert p['counts']['new'] == 3 and c['status'] == 'committed'
    recs = records()
    assert len(recs) == 3
    stored = json.loads(next(iter(recs.values()))['data_json'])
    assert 'Driver_Phone' not in stored and set(stored) >= {'Company', 'Doc_No', 'Status'}  # only mapped columns
    assert dept_db('demo_a').execute('SELECT COUNT(*) FROM ds_record_history').fetchone()[0] == 0
    p2, _ = imp(h, data)                                       # T2: same file again
    assert p2['counts']['unchanged'] == 3 and p2['counts']['new'] == 0
    reordered = csv_of(row('G2', emp='A-003'), row('G1'), row('G1', cp='A-CP-2', status='PENDING', raw='C In Transit'))
    p3, _ = imp(h, reordered)                                  # T3: identity independent of row order
    assert p3['counts']['unchanged'] == 3
    assert dept_db('demo_a').execute('SELECT COUNT(*) FROM ds_record_history').fetchone()[0] == 0
    assert master_db().execute("SELECT COUNT(*) FROM audit_log WHERE action='DATASET_IMPORT'").fetchone()[0] == 3


def test_update_keeps_history_and_new_rows_are_added(ds):
    h, _ = ds
    imp(h, csv_of(row('G1', status='PENDING', raw='C In Transit')))
    p, _ = imp(h, csv_of(row('G1', status='C', raw='C'), row('G3')))
    assert p['counts']['updated'] == 1 and p['counts']['new'] == 1
    hist = dept_db('demo_a').execute('SELECT old_data_json FROM ds_record_history').fetchall()
    assert len(hist) == 1 and json.loads(hist[0][0])['Status'] == 'PENDING'


def test_duplicate_keys_block_commit(ds):
    h, _ = ds
    p = preview(h, csv_of(row('G1'), row('G1'))).get_json()
    assert p['counts']['duplicate'] == 2 and p['blocks'][0]['code'] == 'duplicate_key_in_file'
    r = commit(h, p['id'])
    assert r.status_code == 409 and r.get_json()['code'] == 'duplicate_key_in_file'
    assert records() == {}


def test_rejected_rows_are_skipped_and_downloadable(ds):
    h, _ = ds
    data = csv_of(row('G1'), row('G2', status='C Partially'), row('', line=''), row('G4', branch='=HYPERLINK(1)'))
    p, c = imp(h, data)
    assert p['counts']['new'] == 1 and p['counts']['rejected'] == 3
    r = h.get(f"/api/imports/{p['id']}/rejected.csv")
    text = r.get_data(as_text=True)
    assert text.lstrip('﻿').splitlines()[0] == 'row_no,record_key,reason_code,value,fix'
    assert 'invalid_status' in text and 'missing_key' in text and 'unknown_branch' in text
    assert '98000000' not in text  # unkept columns never reach exports


def test_missing_is_window_scoped_and_cleared_on_return(ds):
    h, _ = ds
    imp(h, csv_of(row('G9', day='2026-03-10', window='2026-03-01,2026-03-31')))   # a March file
    imp(h, csv_of(row('G1'), row('G2'), row('G3'), row('G4'), row('G5')))
    # the April file omits G2 (a 20 % drop, within MPCP_DROP_REVIEW_PCT); G9 (March) is outside the window
    p, _ = imp(h, csv_of(row('G1'), row('G3'), row('G4'), row('G5')))
    assert p['counts']['missing'] == 1
    recs = records()
    k2 = [k for k in recs if '"G2"' in k][0]
    k9 = [k for k in recs if '"G9"' in k][0]
    assert recs[k2]['missing_since'] == p['id'] and recs[k9]['missing_since'] is None
    assert recs[k2]['deactivated_at'] is None  # flagged, still active and counted
    miss = h.get(f"/api/datasets/{ds[1]['id']}/missing").get_json()
    assert [m['record_key'] for m in miss['rows']] == [k2]
    imp(h, csv_of(row('G1'), row('G2'), row('G3'), row('G4'), row('G5')))
    assert records()[k2]['missing_since'] is None


def test_undo_then_reactivation_needs_a_tick(ds):
    h, d = ds
    _, c1 = imp(h, csv_of(row('G1', status='PENDING')))
    _, c2 = imp(h, csv_of(row('G1', status='C'), row('G2')))
    assert h.post(f"/api/imports/{c1['id']}/undo", json={'reason': 'test'}).get_json()['code'] == 'batch_undo_blocked'
    u = h.post(f"/api/imports/{c2['id']}/undo", json={'reason': 'wrong file'})
    assert u.status_code == 200 and u.get_json()['status'] == 'rolled_back'
    recs = records()
    g1 = [v for k, v in recs.items() if '"G1"' in k][0]
    g2 = [v for k, v in recs.items() if '"G2"' in k][0]
    assert g1['status'] == 'PENDING' and g1['deactivated_at'] is None      # update reversed
    assert g2['deactivated_at'] and 'undo' in g2['deactivated_reason']      # created record deactivated, not deleted
    p = preview(h, csv_of(row('G1', status='PENDING'), row('G2'))).get_json()
    assert p['counts']['skipped'] == 1 and p['counts']['needs_decision'] == 1   # T29: not without a tick
    key = [r['record_key'] for r in p['rows'] if r['outcome'] == 'skipped'][0]
    moda = login('moda')                                                       # dept_head: cannot tick
    assert moda.put(f"/api/imports/{p['id']}/decisions",
                    json={'decisions': [{'record_key': key, 'kind': 'reactivate'}]}).status_code == 403
    r = h.put(f"/api/imports/{p['id']}/decisions", json={'decisions': [{'record_key': key, 'kind': 'reactivate'}]})
    assert r.status_code == 200 and r.get_json()['decisions'] == {key: True}
    c = commit(h, p['id']).get_json()
    assert c['counts']['reactivated'] == 1
    assert records()[key]['deactivated_at'] is None


def test_stale_preview_is_refused(ds):
    h, _ = ds
    p1 = preview(h, csv_of(row('G1'))).get_json()
    p2 = preview(h, csv_of(row('G1'), row('G2'))).get_json()
    assert commit(h, p1['id']).status_code == 200
    r = commit(h, p2['id'])                                   # T13: G1 is no longer new
    assert r.status_code == 409 and r.get_json()['code'] == 'preview_stale'
    assert h.get(f"/api/imports/{p2['id']}").get_json()['status'] == 'previewed'
    assert h.post(f"/api/imports/{p2['id']}/repreview", json={}).get_json()['counts']['unchanged'] == 1
    assert commit(h, p2['id']).status_code == 200


def test_insert_only_and_one_dataset_per_cp(ds):
    h, d = ds
    imp(h, csv_of(row('G1')))
    p = preview(h, csv_of(row('G1', status='NC'), row('G5')), mode='insert_only').get_json()
    assert p['counts']['new'] == 1 and p['counts']['rejected'] == 1
    assert [r['reason'] for r in p['rows'] if r['outcome'] == 'rejected'] == ['exists']
    r = h.post('/api/datasets', json={'code': 'OTHER', 'name': 'Other', 'companies': ['STPL'], 'cps': ['A-CP-1']})
    assert r.status_code == 409 and r.get_json()['code'] == 'cp_already_linked'
    r = h.put(f"/api/datasets/{d['id']}", json={'name': 'x', 'companies': ['STPL'], 'key': 'Doc_No'})
    assert r.status_code == 409 and r.get_json()['code'] == 'key_change_not_allowed'


def test_committing_marker_blocks_writes_and_recovers(ds):
    h, _ = ds
    p = preview(h, csv_of(row('G1'))).get_json()
    db = dept_db('demo_a')
    db.execute("UPDATE import_batches SET status='committing', committing_pid=?, committing_host=?, "
               "committing_started_at=datetime('now','localtime') WHERE id=?", (os.getpid(), socket.gethostname(), p['id']))
    db.commit()
    r = h.post('/api/perf/quick', json={'date': '2026-11-10', 'emp_code': 'A-002', 'cp_ref': 'A-CP-1',
                                        'total': 1, 'compliant': 1})
    assert r.status_code == 409 and r.get_json()['code'] == 'import_running' and r.headers['Retry-After'] == '30'
    assert commit(h, p['id']).get_json()['code'] == 'import_running'      # T45: a second commit waits
    db.execute("UPDATE import_batches SET committing_pid=999999 WHERE id=?", (p['id'],))   # the process died
    db.commit()
    r = h.post('/api/perf/quick', json={'date': '2026-11-10', 'emp_code': 'A-002', 'cp_ref': 'A-CP-1',
                                        'total': 1, 'compliant': 1})
    # the marker is gone; the CP is dataset-fed (DM-4 guard), so the write is refused for that reason instead
    assert r.get_json()['code'] == 'dataset_fed_cp'
    b = h.get(f"/api/imports/{p['id']}").get_json()
    assert b['status'] == 'failed' and b['error'] == 'commit_interrupted'
    assert records() == {}


def test_commit_is_idempotent_and_expired_batches_refuse(ds):
    h, _ = ds
    p, c = imp(h, csv_of(row('G1')))
    again = commit(h, p['id'])
    assert again.status_code == 200 and again.get_json()['replayed'] is True
    p2 = preview(h, csv_of(row('G2'))).get_json()
    db = dept_db('demo_a')
    db.execute("UPDATE import_batches SET expires_at='2000-01-01T00:00:00' WHERE id=?", (p2['id'],))
    db.commit()
    r = commit(h, p2['id'])
    assert r.status_code == 410 and r.get_json()['code'] == 'batch_expired'


def test_row_drop_needs_an_admin(ds):
    h, _ = ds
    imp(h, csv_of(*[row(f'G{i}') for i in range(10)]))
    p = preview(h, csv_of(*[row(f'G{i}') for i in range(5)])).get_json()
    assert p['counts']['review'] == ['row_drop']
    r = commit(h, p['id'])
    assert r.status_code == 409 and r.get_json()['code'] == 'decisions_required'
    h.put(f"/api/imports/{p['id']}/decisions", json={'decisions': [{'record_key': '*', 'kind': 'accept_drop'}]})
    assert commit(h, p['id']).status_code == 200


def test_permissions(ds):
    h, d = ds
    staff = login('staffa')
    assert preview(staff, csv_of(row('G1'))).status_code == 403
    assert staff.get('/api/imports').status_code == 403
    moda = login('moda')  # dept_head: perf.import, not datasets.manage
    p = preview(moda, csv_of(row('G1'))).get_json()
    assert commit(moda, p['id']).status_code == 200
    assert moda.post(f"/api/imports/{p['id']}/undo", json={'reason': 'x'}).status_code == 403
    assert moda.post('/api/datasets', json={'code': 'X'}).status_code == 403
    assert h.get('/api/imports').status_code == 200


def test_import_file_cli(ds, tmp_path):
    f = tmp_path / 'g.csv'
    f.write_bytes(csv_of(row('G1'), row('G2')))
    env = dict(os.environ, MPCP_DATA_DIR=DATA, PYTHONIOENCODING='utf-8')
    cmd = [sys.executable, os.path.join(ROOT, 'tools', 'import_file.py'), str(f), '--dataset', 'T_GDR',
           '--dept', 'demo_a', '--json']
    r = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0 and json.loads(r.stdout)['reason_code'] == 'preview_only'
    assert records() == {}
    r = subprocess.run(cmd + ['--commit-if-clean', '--yes'], cwd=ROOT, env=env, capture_output=True, text=True,
                       timeout=120)
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout)['status'] == 'ok' and len(records()) == 2
    bad = tmp_path / 'b.csv'
    bad.write_bytes(csv_of(row('G3', status='C Partially')))
    r = subprocess.run([*cmd[:2], str(bad), *cmd[3:], '--commit-if-clean', '--yes'], cwd=ROOT, env=env,
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 3 and json.loads(r.stdout)['status'] == 'needs_review'
    assert r.returncode != 0 and len(records()) == 2
    assert subprocess.run(cmd + ['--commit-if-clean'], cwd=ROOT, env=env, capture_output=True,
                          timeout=120).returncode == 2   # --yes required


def test_structure_change_is_refused(ds):
    h, _ = ds
    r = preview(h, b'Company,Doc_No\nSTPL,G1\n')
    assert r.status_code == 422 and r.get_json()['code'] == 'structure_changed'
    assert 'Status' in r.get_json()['details']['missing']


def test_owner_check_warn_always_resolves_one_employee(ds):
    """An accepted row must name exactly one employee: ds_records.emp_id is NOT NULL."""
    h, d = ds
    a = login('admin_demo', dept='demo_a')
    assert a.put(f"/api/datasets/{d['id']}", json=dict(d, owner_check='warn')).status_code == 200
    db = dept_db('demo_a')
    # ux_employees_code skips deleted rows, so a re-created employee shares the old code
    db.execute("INSERT INTO employees(id,emp_code,name,deleted_at) VALUES('A3OLD','A-003','Old row','2026-01-01')")
    db.commit()
    db.close()
    p, c = imp(h, csv_of(row('G9', cp='A-CP-2', emp='A-003')))  # A-003 owns no A-CP-2: warned, not rejected
    assert p['counts']['new'] == 1 and p['summary']['warnings']['not_owner_on_date'] == 1
    assert [r['emp_id'] for r in records().values()] == ['A3']  # the live row, never NULL
    db = dept_db('demo_a')
    db.execute("UPDATE employees SET deleted_at='2026-02-01' WHERE id='A3'")   # now no live row holds the code
    db.commit()
    db.close()
    pr = preview(h, csv_of(row('G8', cp='A-CP-2', emp='A-003')))
    assert pr.status_code == 200, pr.get_json()
    b = pr.get_json()
    assert b['counts'].get('new', 0) == 0
    assert [r['reason'] for r in b['rows'] if r['outcome'] == 'rejected'] == ['ambiguous_emp']
    assert commit(h, b['id']).status_code == 200                # commits nothing; no IntegrityError
    assert len(records()) == 1


def test_full_replace_keeps_a_record_whose_file_row_was_rejected(ds):
    """A rejected row is not imported; it must not deactivate the stored record either."""
    h, _ = ds
    imp(h, csv_of(row('G1'), row('G2')))
    a = login('admin_demo', dept='demo_a')
    p = preview(a, csv_of(row('G1'), row('G2', branch='NOPE')), mode='full_replace')
    assert p.status_code == 200, p.get_json()
    b = p.get_json()
    assert b['counts']['rejected'] == 1 and not b['counts'].get('deactivated')
    c = a.post(f"/api/imports/{b['id']}/commit",
               json={'confirm': f'T_GDR {W.replace(",", "..")}', 'reason': 'partial resend'})
    assert c.status_code == 200, c.get_json()
    assert [r['deactivated_at'] for r in records().values()] == [None, None]
