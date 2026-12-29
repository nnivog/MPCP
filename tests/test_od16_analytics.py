"""OD-DM16: By Location and By Sector read the Locations and Sectors masters.

Before the fix by_location selected p.loc (no such column) and swallowed the
error, so it always returned {}; by_sector grouped by the free-text employees.dept."""
from conftest import dept_db, login


def seed_links():
    db = dept_db('demo_a')
    db.execute("INSERT INTO locations(id,code,name,type) VALUES('L1','BIR','Birgunj','Office')")
    db.execute("INSERT INTO locations(id,code,name,type) VALUES('L2','NPJ','Nepalgunj','Office')")
    db.execute("INSERT INTO sectors(id,code,name,color) VALUES('S1','WhBAT','Warehouse Battery','#ff0000')")
    db.execute("INSERT INTO emp_locations(emp_id,loc_id,is_primary) VALUES('A2','L2',0)")
    db.execute("INSERT INTO emp_locations(emp_id,loc_id,is_primary) VALUES('A2','L1',1)")  # primary wins
    db.execute("INSERT INTO emp_sectors(emp_id,sector_id,is_primary) VALUES('A2','S1',1)")
    db.execute("UPDATE employees SET dept='SomethingElse' WHERE id='A2'")
    db.commit()


def enter(client, emp, cp, total, comp):
    # actual_val drives today's first-entry status rule (calc_status against the CP target)
    r = client.post('/api/perf/quick', json={'date': '2026-11-10', 'emp_code': emp, 'cp_ref': cp,
                                              'total': total, 'compliant': comp,
                                              'actual_val': round(comp / total * 100)})
    assert r.status_code == 200, r.get_json()


def test_by_location_and_by_sector_use_the_masters(env):
    seed_links()
    h = login('heada')
    enter(h, 'A-002', 'A-CP-1', 10, 10)   # C, linked to BIR / Warehouse Battery
    enter(h, 'A-003', 'A-CP-1', 10, 1)    # NC, no links
    loc = h.get('/api/analytics/by_location?fy=2083-84').get_json()
    assert set(loc) == {'Birgunj', 'Unassigned'}
    # Phase 2b: the figure is the policy score, not the status share. A-003's one
    # result reached 10 of the CP's 95 target, which is 10.53 % achieved — the old
    # share counted it as a flat 0 because the row was simply not compliant.
    assert loc['Birgunj']['score_pct'] == 100.0 and loc['Birgunj']['rag'] == 'green'
    assert loc['Unassigned']['score_pct'] == 10.53 and loc['Unassigned']['rag'] == 'red'
    # ... and the submission figure travels with it, so "green" cannot hide the fact
    # that A-002 filed 1 of the 24 results two CPs over twelve months owed (OD-S2 a).
    assert loc['Birgunj'] == {'score_pct': 100.0, 'rag': 'green', 'scored': 1, 'missing': 23,
                              'pending': 0, 'expected': 24, 'submission_pct': 4.17,
                              'results': 24, 'compliant': 1, 'non_compliant': 0}
    sec = h.get('/api/analytics/by_sector?fy=2083-84').get_json()
    assert set(sec) == {'Warehouse Battery', 'Unassigned'}
    assert sec['Warehouse Battery']['score_pct'] == 100.0
    assert sec['Warehouse Battery']['color'] == '#ff0000'
    assert sec['Warehouse Battery']['emp_count'] == 1
    assert 'SomethingElse' not in sec  # employees.dept no longer drives the grouping


def test_an_old_fy_reports_what_was_owed_rather_than_nothing(env):
    """OD-S2 (a): an FY with no results is not silence. The assignment says those
    results were owed, so the report says they are missing and scores nothing."""
    seed_links()
    h = login('heada')
    loc = h.get('/api/analytics/by_location?fy=2070-71').get_json()
    assert loc, 'an FY with owed-but-unsubmitted results must not come back empty'
    assert all(v['score_pct'] is None and v['rag'] == 'grey' for v in loc.values())
    assert all(v['submission_pct'] == 0.0 and v['missing'] > 0 for v in loc.values())
