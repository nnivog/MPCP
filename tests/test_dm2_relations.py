"""DM-2: ownership and employee-link uploads (plan B.1, B.2 rule 6, T17, T53; C.10 E20). Demo data only."""
import io

import openpyxl
import pytest

from conftest import dept_db, login

OWN = ['Item_Type', 'Item_Ref', 'Emp_Code', 'Action', 'Valid_From', 'Primary']
LNK = ['Emp_Code', 'Link_Type', 'Code', 'Action', 'Primary']


def up(client, kind, rows):
    wb = openpyxl.Workbook()
    for r in rows:
        wb.active.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    p = client.c.post('/api/imports/preview', data={'kind': kind, 'file': (io.BytesIO(buf.getvalue()), 'r.xlsx')},
                      headers={'X-CSRF-Token': client.csrf}, content_type='multipart/form-data')
    assert p.status_code == 200, p.get_json()
    return p.get_json()


def go(client, kind, rows):
    p = up(client, kind, rows)
    c = client.post(f"/api/imports/{p['id']}/commit", json={})
    assert c.status_code == 200, c.get_json()
    return p, c.get_json()


def open_asg(cp='cpA1', emp=None):
    q = "SELECT emp_id, valid_from, is_primary FROM cp_assignments WHERE cp_id=? AND valid_to IS NULL AND responsibility='owner'"
    rows = dept_db('demo_a').execute(q, (cp,)).fetchall()
    return {r[0]: (r[1], r[2]) for r in rows}


@pytest.fixture
def h(env):
    return login('heada')


def test_add_owner_with_valid_from_and_primary_then_undo(h):
    p, c = go(h, 'ownership', [OWN, ['CP', 'A-CP-1', 'A-001', 'add', '2025-07-17', 'Y']])
    assert p['counts']['new'] == 1
    a = open_asg()
    assert a['A1'] == ('2025-07-17', 1)
    assert sum(v[1] for v in a.values()) == 1                                    # one primary per CP
    u = h.post(f"/api/imports/{p['id']}/undo", json={'reason': 'wrong'})
    assert u.status_code == 200
    db = dept_db('demo_a')
    assert 'A1' not in open_asg()
    hist = db.execute("SELECT COUNT(*) FROM cp_assignments WHERE cp_id='cpA1' AND emp_id='A1'").fetchone()[0]
    assert hist == 0                                                              # no false history left behind


def test_backdating_refuses_overlap_and_later_dates(h):
    db = dept_db('demo_a')
    db.execute("UPDATE cp_assignments SET valid_from='2026-06-01' WHERE cp_id='cpA1' AND emp_id IN ('A2','A3')")
    db.execute("INSERT INTO cp_assignments(cp_id,emp_id,responsibility,is_primary,valid_from,valid_to) "
               "VALUES('cpA1','A2','owner',0,'2025-01-01','2025-12-31')")
    db.commit()
    p = up(h, 'ownership', [OWN, ['CP', 'A-CP-1', 'A-002', 'add', '2025-06-01', ''],
                            ['CP', 'A-CP-1', 'A-003', 'add', '2026-01-15', '']])
    reasons = {r['record_key']: r for r in p['rows']}
    assert reasons['CP|A-CP-1|A-002']['outcome'] == 'rejected' and 'overlaps' in reasons['CP|A-CP-1|A-002']['reason']
    assert reasons['CP|A-CP-1|A-003']['outcome'] == 'updated'                     # co-owner may back-date
    h.post(f"/api/imports/{p['id']}/commit", json={})
    assert open_asg()['A3'][0] == '2026-01-15'


def test_remove_owner_closes_the_assignment_including_emp_cps(h):
    db = dept_db('demo_a')
    db.execute("DELETE FROM cp_owners WHERE cp_id='cpA1' AND emp_id='A3'")
    db.execute("INSERT INTO emp_cps(emp_id, cp_id) VALUES('A3','cpA1')")          # owner kept only in emp_cps
    db.commit()
    p, c = go(h, 'ownership', [OWN, ['CP', 'A-CP-1', 'A-003', 'remove', '', '']])
    assert p['counts']['updated'] == 1
    assert 'A3' not in open_asg()                                                 # E20: both legacy tables
    closed = dept_db('demo_a').execute("SELECT valid_to FROM cp_assignments WHERE cp_id='cpA1' AND emp_id='A3'").fetchone()[0]
    assert closed                                                                 # closed, not deleted
    p2 = up(h, 'ownership', [OWN, ['CP', 'A-CP-1', 'A-003', 'remove', '', '']])
    assert p2['counts']['unchanged'] == 1


def test_employee_links_and_one_primary_location(h):
    db = dept_db('demo_a')
    db.execute("INSERT INTO locations(id,code,name,type) VALUES('L1','BIR','Birgunj','Office')")
    db.execute("INSERT INTO locations(id,code,name,type) VALUES('L2','NPJ','Nepalgunj','Office')")
    db.execute("INSERT INTO sectors(id,code,name) VALUES('S1','WhBAT','Warehouse Battery')")
    db.commit()
    p, c = go(h, 'emp_links', [LNK, ['A-002', 'Location', 'BIR', 'add', 'Y'], ['A-002', 'Location', 'NPJ', 'add', 'Y'],
                               ['A-002', 'Sector', 'WhBAT', 'add', ''], ['A-002', 'Location', 'KTM', 'add', '']])
    assert p['counts']['new'] == 3 and p['counts']['rejected'] == 1
    prim = dept_db('demo_a').execute("SELECT loc_id FROM emp_locations WHERE emp_id='A2' AND is_primary=1").fetchall()
    assert [r[0] for r in prim] == ['L2']                                          # the last one named wins
    u = h.post(f"/api/imports/{p['id']}/undo", json={'reason': 'x'})
    assert u.status_code == 200
    assert dept_db('demo_a').execute("SELECT COUNT(*) FROM emp_locations WHERE emp_id='A2'").fetchone()[0] == 0


def test_primary_owner_action(h):
    r = h.post('/api/cps/cpA1/primary_owner', json={'emp_code': 'A-003', 'reason': 'named by HOD'})
    assert r.status_code == 200
    assert open_asg()['A3'][1] == 1 and open_asg()['A2'][1] == 0
    r = h.post('/api/cps/cpA1/primary_owner', json={'emp_code': 'A-002'})
    assert open_asg()['A2'][1] == 1 and open_asg()['A3'][1] == 0
    assert h.post('/api/cps/cpA1/primary_owner', json={'emp_code': 'A-001'}).status_code == 404   # not an owner
    assert login('staffa').post('/api/cps/cpA1/primary_owner', json={'emp_code': 'A-002'}).status_code == 403


def test_undo_of_a_removed_primary_link_restores_the_flag(h):
    db = dept_db('demo_a')
    db.execute("INSERT INTO locations(id,code,name,type) VALUES('L1','BIR','Birgunj','Office')")
    db.execute("INSERT INTO emp_locations(emp_id,loc_id,is_primary) VALUES('A2','L1',1)")
    db.commit()
    p, c = go(h, 'emp_links', [LNK, ['A-002', 'Location', 'BIR', 'remove', '']])
    assert p['counts']['updated'] == 1
    assert dept_db('demo_a').execute("SELECT COUNT(*) FROM emp_locations WHERE emp_id='A2'").fetchone()[0] == 0
    assert h.post(f"/api/imports/{p['id']}/undo", json={'reason': 'wrong row'}).status_code == 200
    back = dept_db('demo_a').execute("SELECT loc_id, is_primary FROM emp_locations WHERE emp_id='A2'").fetchall()
    assert [tuple(r) for r in back] == [('L1', 1)]                     # the link and its primary flag
