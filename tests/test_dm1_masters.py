"""DM-1: master upload on the import engine (plan B, C.6, F.1, T16, T17, T21, T54; C.10 E25, E27; OD-DM8).
Synthetic demo data only (conftest)."""
import io
import json

import openpyxl
import pytest

from conftest import dept_db, login, master_db


def xlsx(rows):
    wb = openpyxl.Workbook()
    for r in rows:
        wb.active.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def preview(client, kind, rows, owners='add'):
    return client.c.post('/api/imports/preview', data={'kind': kind, 'owners': owners,
                                                       'file': (io.BytesIO(xlsx(rows)), 'm.xlsx')},
                         headers={'X-CSRF-Token': client.csrf}, content_type='multipart/form-data')


def commit(client, bid, **body):
    return client.post(f'/api/imports/{bid}/commit', json=body)


@pytest.fixture
def heada(env):
    return login('heada')


def test_employee_upload_preview_commit_and_undo(heada):
    h = heada
    p = preview(h, 'employees', [['Emp_Code', 'Name', 'Role', 'Manager_Code'],
                                 ['A-002', 'Staff A', 'Supervisor', None],        # update (role)
                                 ['A-050', 'New Person', 'Officer', 'A-001'],     # new
                                 ['a-003', 'Staff A2', None, None]]).get_json()   # case-insensitive key: unchanged
    assert (p['counts']['updated'], p['counts']['new'], p['counts']['unchanged']) == (1, 1, 1), p['counts']
    upd = [r for r in p['rows'] if r['outcome'] == 'updated'][0]
    assert json.loads(upd['before_json'])['changes']['role'] == ['Demo role', 'Supervisor']   # old -> new shown
    c = commit(h, p['id']).get_json()
    assert c['status'] == 'committed'
    db = dept_db('demo_a')
    assert db.execute("SELECT role FROM employees WHERE emp_code='A-002'").fetchone()[0] == 'Supervisor'
    assert db.execute("SELECT m.emp_code FROM employees e JOIN employees m ON m.id=e.manager_id "
                      "WHERE e.emp_code='A-050'").fetchone()[0] == 'A-001'
    u = h.post(f"/api/imports/{p['id']}/undo", json={'reason': 'wrong file'})
    assert u.status_code == 200 and u.get_json()['status'] == 'rolled_back'
    db = dept_db('demo_a')
    assert db.execute("SELECT role FROM employees WHERE emp_code='A-002'").fetchone()[0] == 'Demo role'
    assert db.execute("SELECT deleted_at FROM employees WHERE emp_code='A-050'").fetchone()[0]   # deactivated, kept
    assert master_db().execute("SELECT COUNT(*) FROM audit_log WHERE action='IMPORT_UNDO'").fetchone()[0] == 1


def test_undo_refused_after_a_later_edit_or_use(heada):
    h = heada
    # a new CP must arrive scoreable (scoring policy 3.1/3.2), so the import carries
    # the direction and tolerance the CP form also requires
    # Weight 0 because A-MP-1's two CPs already total 100: a third CP without one
    # would leave the MP unscoreable, which the import now refuses (policy 3.4)
    p = preview(h, 'cps', [['Ref', 'Title', 'MP_Ref', 'Direction', 'Target_Val', 'Tolerance_Pct', 'Weight'],
                           ['A-CP-7', 'New CP', 'A-MP-1', 'higher_better', '95', '5', '0']]).get_json()
    commit(h, p['id'])
    db = dept_db('demo_a')
    cid = db.execute("SELECT id FROM cps WHERE ref='A-CP-7'").fetchone()[0]
    db.execute("UPDATE cps SET title='Edited later' WHERE id=?", (cid,))
    db.commit()
    r = h.post(f"/api/imports/{p['id']}/undo", json={'reason': 'x'})
    assert r.status_code == 409 and r.get_json()['code'] == 'batch_undo_blocked'
    p2 = preview(h, 'employees', [['Emp_Code', 'Name'], ['A-060', 'Someone']]).get_json()
    commit(h, p2['id'])
    db = dept_db('demo_a')
    eid = db.execute("SELECT id FROM employees WHERE emp_code='A-060'").fetchone()[0]
    db.execute("INSERT INTO cp_owners(cp_id, emp_id) VALUES('cpA1', ?)", (eid,))
    db.execute("INSERT INTO cp_assignments(cp_id,emp_id,responsibility,is_primary,valid_from) VALUES('cpA1',?, 'owner',0,'2026-01-01')", (eid,))
    db.commit()
    r = h.post(f"/api/imports/{p2['id']}/undo", json={'reason': 'x'})
    assert r.status_code == 409 and 'in use' in r.get_json()['detail']          # E27


def test_sensitive_change_needs_a_tick_and_reason(heada):
    h = heada
    r = h.post('/api/perf/quick', json={'date': '2026-11-10', 'emp_code': 'A-002', 'cp_ref': 'A-CP-1', 'total': 5,
                                        'compliant': 5, 'actual_val': 100})
    assert r.status_code == 200                                                 # A-CP-1 is now in use
    p = preview(h, 'cps', [['Ref', 'Target'], ['A-CP-1', '98%']]).get_json()
    assert p['counts']['needs_decision'] == 1
    r = commit(h, p['id'])
    assert r.status_code == 409 and r.get_json()['code'] == 'decisions_required'
    key = 'A-CP-1'
    r = h.put(f"/api/imports/{p['id']}/decisions", json={'decisions': [{'record_key': key, 'kind': 'sensitive'}]})
    assert r.status_code == 400 and r.get_json()['code'] == 'reason_required'
    h.put(f"/api/imports/{p['id']}/decisions",
          json={'decisions': [{'record_key': key, 'kind': 'sensitive', 'reason': 'new SLA from 2083'}]})
    assert commit(h, p['id']).status_code == 200
    v = dept_db('demo_a').execute("SELECT reason FROM cp_versions WHERE cp_id='cpA1' ORDER BY version DESC").fetchone()[0]
    assert 'new SLA from 2083' in v
    # the old one-request route rejects sensitive changes and points to Master Upload
    data = xlsx([['Ref', 'Target'], ['A-CP-1', '97%']])
    r = h.c.post('/api/cps/import_excel', data={'file': (io.BytesIO(data), 'c.xlsx')},
                 headers={'X-CSRF-Token': h.csrf}, content_type='multipart/form-data').get_json()
    assert r['rejected'] == 1 and 'Master Upload' in r['errors'][0]


def test_rules_deleted_keys_duplicates_and_owners(heada):
    h = heada
    db = dept_db('demo_a')
    db.execute("UPDATE mps SET deleted_at='2026-01-01' WHERE ref='A-MP-1'")
    db.commit()
    p = preview(h, 'mps', [['Ref', 'Title'], ['A-MP-1', 'Revived?'], ['A-MP-5', 'One'], ['A-MP-5', 'Two'],
                           ['A-MP-6', 'Fine']]).get_json()
    reasons = {r['record_key']: (r['outcome'], r['reason']) for r in p['rows']}
    assert reasons['A-MP-1'] == ('rejected', 'deleted, restore first')
    assert p['counts']['duplicate'] == 2 and p['counts']['new'] == 1
    assert commit(h, p['id']).status_code == 200                                # duplicates do not block masters
    owners = lambda: {r[0] for r in dept_db('demo_a').execute("SELECT emp_id FROM cp_owners WHERE cp_id='cpA1'")}
    assert owners() == {'A2', 'A3'}
    p = preview(h, 'cps', [['Ref', 'Owner_Codes'], ['A-CP-1', 'A-001']]).get_json()     # additive by default
    commit(h, p['id'])
    assert owners() == {'A1', 'A2', 'A3'}
    p = preview(h, 'cps', [['Ref', 'Owner_Codes'], ['A-CP-1', 'A-001']], owners='replace').get_json()
    commit(h, p['id'])
    assert owners() == {'A1'}
    asg = dept_db('demo_a').execute("SELECT COUNT(*) FROM cp_assignments WHERE cp_id='cpA1' AND valid_to IS NULL").fetchone()[0]
    assert asg == 1                                                             # reconcile ran in the batch


def test_sector_insert_cannot_be_undone(heada):
    h = heada
    p = preview(h, 'sectors', [['Code', 'Name'], ['WhNEW', 'New sector']]).get_json()
    commit(h, p['id'])
    r = h.post(f"/api/imports/{p['id']}/undo", json={'reason': 'x'})
    assert r.status_code == 409 and r.get_json()['code'] == 'undo_not_supported'


def test_lookups_are_master_admin_only_and_live_in_master_db(heada):
    assert preview(heada, 'lookups', [['Category', 'Value'], ['unit', 'Kg']]).status_code == 403
    adm = login('admin_demo', dept='demo_a')
    p = preview(adm, 'lookups', [['Category', 'Value', 'Label'], ['unit', 'Kg', 'Kilogram'],
                                 ['colour', 'Red', '']]).get_json()
    assert p['counts']['new'] == 1 and p['counts']['rejected'] == 1
    assert commit(adm, p['id']).status_code == 200
    assert master_db().execute("SELECT label FROM masters WHERE category='unit' AND value='Kg'").fetchone()[0] == 'Kilogram'
    assert any(b['id'] == p['id'] for b in adm.get('/api/imports').get_json())
    assert all(b['id'] != p['id'] for b in heada.get('/api/imports').get_json())   # E25: not visible to dept_admin


def test_permissions_and_template(heada):
    moda = login('moda')                                                        # dept_head (OD-DM8)
    data = xlsx([['Emp_Code', 'Name'], ['A-070', 'X']])
    r = moda.c.post('/api/employees/import', data={'file': (io.BytesIO(data), 'e.xlsx')},
                    headers={'X-CSRF-Token': moda.csrf}, content_type='multipart/form-data')
    assert r.status_code == 403
    assert preview(moda, 'employees', [['Emp_Code', 'Name'], ['A-070', 'X']]).status_code == 403
    assert login('staffa').get('/api/imports').status_code == 403
    r = heada.get('/api/imports/cps/template')
    wb = openpyxl.load_workbook(io.BytesIO(r.data))
    assert wb.sheetnames == ['Data', 'Instructions', 'Example']
    # the scored part of a CP (policy 3.1) is part of the template, because a new
    # CP cannot be imported without a direction and a tolerance
    assert [c.value for c in wb['Data'][1]] == ['Ref', 'Title', 'Target', 'Frequency', 'Source', 'MP_Ref', 'Status',
                                                'Direction', 'Target_Val', 'Min_Val', 'Max_Val', 'Unit',
                                                'Tolerance_Pct', 'Weight', 'Metric_Type', 'Owner_Codes']


def test_auto_employee_codes_keep_counting_past_999(heada):
    """The suffix is a number: EMP-999 is followed by EMP-1000, not by EMP-1000 twice."""
    from services import master_import as mimp
    db = dept_db('demo_a')
    db.execute("INSERT INTO employees(id,emp_code,name) VALUES('E999','EMP-999','Nine')")
    db.commit()
    assert mimp.next_emp_code(db) == 'EMP-1000'
    db.execute("INSERT INTO employees(id,emp_code,name) VALUES('E1000','EMP-1000','Thousand')")
    db.commit()
    assert mimp.next_emp_code(db) == 'EMP-1001'
    p = preview(heada, 'employees', [['Emp_Code', 'Name'], [None, 'No Code One'], [None, 'No Code Two']])
    assert p.status_code == 200, p.get_json()
    assert commit(heada, p.get_json()['id']).status_code == 200
    codes = [r[0] for r in dept_db('demo_a').execute(
        "SELECT emp_code FROM employees WHERE name LIKE 'No Code%' ORDER BY name")]
    assert len(set(codes)) == 2, codes


def test_a_master_batch_cannot_be_re_previewed(heada):
    """Re-preview belongs to dataset imports; a master batch is resolved, then refused."""
    p = preview(heada, 'employees', [['Emp_Code', 'Name'], ['A-060', 'Repreview Me']])
    assert p.status_code == 200, p.get_json()
    r = heada.post(f"/api/imports/{p.get_json()['id']}/repreview", json={'mode': 'upsert'})
    assert r.status_code == 409 and r.get_json()['code'] == 'repreview_not_supported'
