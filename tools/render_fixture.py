"""Dump the API payloads `index.html` renders from, as one JSON fixture.

Pair with `tools/render_check.mjs`: that script loads the page's script in a
minimal DOM and calls every screen with this fixture, which is the only check
the frontend has. It found two defects in Phase 2b-2 — an unfiltered
/api/analytics/summary reporting a 100 % submission rate, and the cascade tree's
MP section silently empty — so it is worth running after any screen change.

    python tools/render_fixture.py          # writes tools/.render_fixture.json
    node tools/render_check.mjs

Builds a throwaway MPCP_DATA_DIR from the demo seed, exactly as the tests do.
No live data is read or written.
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'tests'))
sys.path.insert(0, ROOT)

import conftest as C                                    # noqa: E402  (builds the temp data dir)
from database import demo, runner                       # noqa: E402
from services import aggregation_service as agg         # noqa: E402

FY = '2083-84'
OUT = os.path.join(ROOT, 'tools', '.render_fixture.json')


def _perf(db, emp_id, emp_code, cp_id, cp_ref, pkey, actual, unit='%'):
    db.execute(
        'INSERT INTO perf(id,fy,bs_month,quarter,emp_id,emp_code,mp_id,mp_ref,cp_id,cp_ref,'
        'actual_val,unit,total,compliant,status,period_key,source) '
        'VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
        (f'p{emp_id}{cp_id}{pkey}'.replace('/', ''), pkey.split('/')[0],
         agg._month_of(pkey), 'Q1', emp_id, emp_code, 'mpA1', 'A-MP-1', cp_id, cp_ref,
         actual, unit, 10, 10, 'C', pkey, 'manual'))


def main():
    C.wipe()
    demo.seed(C.A.CFG, runner.migrate_all)
    C.A._post_migration_fixups()

    db = C.dept_db('demo_a')
    # a location, a sector, a role->MP link and an MP owner, so that every screen
    # has something to draw rather than passing on an empty branch
    db.execute("INSERT INTO locations(id,code,name,type,address) "
               "VALUES('L1','BIR','Birgunj','Office','Main road')")
    db.execute("INSERT INTO sectors(id,code,name,color,sort_order) "
               "VALUES('S1','WhBAT','Warehouse Battery','#ff0000',1)")
    db.execute("INSERT INTO emp_locations(emp_id,loc_id,is_primary) VALUES('A2','L1',1)")
    db.execute("INSERT INTO emp_sectors(emp_id,sector_id,is_primary) VALUES('A2','S1',1)")
    db.execute("INSERT OR IGNORE INTO roles(id,name,code,color) VALUES('R1','Demo role','DR','#123456')")
    db.execute("INSERT OR IGNORE INTO emp_roles(emp_id,role_id) VALUES('A2','R1')")
    db.execute("INSERT OR IGNORE INTO role_mps(role_id,mp_id) VALUES('R1','mpA1')")
    db.execute("INSERT OR IGNORE INTO mp_owners(mp_id,emp_id) VALUES('mpA1','A2')")
    # two owners, two CPs, two months: enough that the roll-up is not a single row
    _perf(db, 'A2', 'A-002', 'cpA1', 'A-CP-1', f'{FY}/M01', 91.2)
    _perf(db, 'A2', 'A-002', 'cpA2', 'A-CP-2', f'{FY}/M01', 3.0, 'Days')
    _perf(db, 'A2', 'A-002', 'cpA1', 'A-CP-1', f'{FY}/M02', 95.0)
    _perf(db, 'A3', 'A-003', 'cpA1', 'A-CP-1', f'{FY}/M02', 76.0)
    db.commit()
    db.close()

    h = C.login('heada')
    out = {'currentFY': FY}
    for key, url in [
            ('employees', '/api/employees'), ('mps', '/api/mps'), ('cps', '/api/cps'),
            ('roles', '/api/roles'), ('perf', '/api/perf'), ('cache', '/api/cache'),
            ('locations', '/api/locations'), ('cascade', '/api/cascade'),
            ('sectors', '/api/sectors'), ('authUser', '/api/auth/me'),
            ('dashLayouts', '/api/dashboard_layouts?user=default'),
            ('figures', '/api/analytics/summary'), ('tree', '/api/cascade/tree')]:
        r = h.get(url)
        assert r.status_code == 200, (url, r.status_code)
        out[key] = r.get_json()
    with open(OUT, 'w', encoding='utf-8') as fh:
        json.dump(out, fh, indent=1)
    C.wipe()
    print(f'{OUT}\nby_fy: {out["figures"]["by_fy"]}')


if __name__ == '__main__':
    main()
