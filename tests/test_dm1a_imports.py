"""DM-1a: legacy import fixes (plan A.3 R5, B.2, C.6 legacy routes, T17 partial, T32).

Synthetic demo data only (conftest). Each import is one transaction with its
audit row; rejected rows are reported and skipped; unknown references never
drop or detach data silently."""
import io

import openpyxl

from conftest import dept_db, login, master_db
from services import audit_service


def upload(client, url, data, name):
    return client.c.post(url, data={'file': (io.BytesIO(data), name)},
                         headers={'X-CSRF-Token': client.csrf}, content_type='multipart/form-data')


def xlsx(rows):
    wb = openpyxl.Workbook()
    ws = wb.active
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def audits(action):
    return master_db().execute('SELECT COUNT(*) FROM audit_log WHERE action=?', (action,)).fetchone()[0]


# ── employees ──────────────────────────────────────────────────────────────
EMP_HDR = ['emp_code', 'name', 'role', 'level', 'department', 'manager_code', 'email']


def test_employee_xlsx_reads_from_row_2_and_skips_template_examples(env):
    h = login('heada')
    data = xlsx([EMP_HDR,
                 ['A-010', 'First Real Person', 'Officer', 3, 'Ops', 'A-001', 'f@x.np'],   # row 2: was lost before
                 ['EMP000001', 'John Doe', 'Manager - Logistics', 2, 'CVBU', '', 'john@example.com'],
                 ['A-011', 'Second Person', 'Officer', 3, 'Ops', 'A-010', '']])
    r = upload(h, '/api/employees/import', data, 'e.xlsx').get_json()
    assert r['added'] == 2 and r['skipped'] == 1 and r['rejected'] == 0, r
    assert [o['reason'] for o in r['rows'] if o['outcome'] == 'skipped'] == ['template example row']
    db = dept_db('demo_a')
    codes = {x[0] for x in db.execute('SELECT emp_code FROM employees')}
    assert {'A-010', 'A-011'} <= codes and 'EMP000001' not in codes
    mgr = db.execute("SELECT m.emp_code FROM employees e JOIN employees m ON m.id=e.manager_id "
                     "WHERE e.emp_code='A-011'").fetchone()[0]
    assert mgr == 'A-010'  # a manager added earlier in the same file resolves
    assert audits('EMP_IMPORT') == 1


def test_employee_blank_keeps_value_and_clear_token_clears(env):
    h = login('heada')
    db = dept_db('demo_a')
    db.execute("UPDATE employees SET role='Driver', email='a2@x.np' WHERE emp_code='A-002'")
    db.commit()
    csv = 'Emp_Code,Name,Role,Level,Email\nA-002,Staff A,,,#CLEAR\n'
    r = upload(h, '/api/employees/import', csv.encode(), 'e.csv').get_json()
    assert r['updated'] == 1, r
    row = dept_db('demo_a').execute("SELECT role, email, level FROM employees WHERE emp_code='A-002'").fetchone()
    assert row['role'] == 'Driver' and row['email'] == '' and row['level'] == 3
    again = upload(h, '/api/employees/import', csv.encode(), 'e.csv').get_json()
    assert again['updated'] == 0 and again['rows'][0]['reason'] == 'unchanged'


def test_employee_unknown_manager_rejects_only_that_row(env):
    h = login('heada')
    csv = 'Emp_Code,Name,Manager_Code\nA-020,Good Row,A-001\nA-021,Bad Row,NOPE-9\n'
    r = upload(h, '/api/employees/import', csv.encode(), 'e.csv').get_json()
    assert r['added'] == 1 and r['rejected'] == 1
    assert 'unknown manager code NOPE-9' in r['errors'][0]
    codes = {x[0] for x in dept_db('demo_a').execute('SELECT emp_code FROM employees')}
    assert 'A-020' in codes and 'A-021' not in codes


# ── MPs and CPs ────────────────────────────────────────────────────────────
def test_mp_import_rejects_unknown_owner_and_audits(env):
    h = login('heada')
    db = dept_db('demo_a')
    db.execute("UPDATE employees SET deleted_at='2026-01-01' WHERE emp_code='A-003'")
    db.commit()
    data = xlsx([['Ref', 'Title', 'Target', 'Frequency', 'Owner_Codes'],
                 ['A-MP-1', 'Demo managing point A', '', '', 'A-001,GHOST-1'],   # unknown owner
                 ['A-MP-2', 'New MP', '100%', 'Monthly', 'A-003'],               # deleted employee
                 ['A-MP-3', 'Another MP', '', '', 'A-001']])
    r = upload(h, '/api/mps/import_excel', data, 'm.xlsx').get_json()
    assert r['added'] == 1 and r['rejected'] == 2, r
    assert any('GHOST-1' in e for e in r['errors']) and any('A-003' in e for e in r['errors'])
    owners = {x[0] for x in dept_db('demo_a').execute("SELECT emp_id FROM mp_owners WHERE mp_id='mpA1'")}
    assert owners == {'A1'}  # untouched: the rejected row wrote nothing
    assert audits('MP_IMPORT') == 1


def test_mp_import_blank_cells_keep_values_and_unchanged_rows_write_no_version(env):
    h = login('heada')
    db = dept_db('demo_a')
    before = db.execute("SELECT COUNT(*) FROM mp_versions WHERE mp_id='mpA1'").fetchone()[0]
    data = xlsx([['Ref', 'Title', 'Target', 'Frequency', 'KPI_Total'], ['A-MP-1', None, None, None, None]])
    r = upload(h, '/api/mps/import_excel', data, 'm.xlsx').get_json()
    assert r['unchanged'] == 1 and r['updated'] == 0
    row = dept_db('demo_a').execute("SELECT title, target, freq FROM mps WHERE id='mpA1'").fetchone()
    assert row['title'] == 'Demo managing point A' and row['target'] == '100%' and row['freq'] == 'Monthly'
    assert dept_db('demo_a').execute("SELECT COUNT(*) FROM mp_versions WHERE mp_id='mpA1'").fetchone()[0] == before


def test_cp_import_unknown_mp_ref_never_detaches(env):
    h = login('heada')
    data = xlsx([['Ref', 'Title', 'Target', 'Frequency', 'Source', 'MP_Ref', 'Owner_Codes'],
                 ['A-CP-1', 'Demo checking point A1', '95%', 'Daily', 'Manual', 'NO-SUCH-MP', ''],
                 ['A-CP-2', 'Renamed CP', None, None, None, None, None]])
    r = upload(h, '/api/cps/import_excel', data, 'c.xlsx').get_json()
    assert r['rejected'] == 1 and r['updated'] == 1, r
    assert 'unknown MP_Ref NO-SUCH-MP' in r['errors'][0]
    db = dept_db('demo_a')
    assert db.execute("SELECT mp_id FROM cps WHERE id='cpA1'").fetchone()[0] == 'mpA1'
    cp2 = db.execute("SELECT title, mp_id, target FROM cps WHERE id='cpA2'").fetchone()
    assert cp2['title'] == 'Renamed CP' and cp2['mp_id'] == 'mpA1' and cp2['target'] == '3 Days'
    assert audits('CP_IMPORT') == 1


# ── performance imports: one transaction per file ──────────────────────────
def perf_rows():
    return dept_db('demo_a').execute('SELECT emp_code, cp_ref, period_key, total, compliant FROM perf '
                                     'ORDER BY 1,2,3').fetchall()


def test_perf_import_is_atomic_per_file(env):
    h = login('heada')
    before = [tuple(r) for r in perf_rows()]
    csv = ('FY,BS_Month,Emp_Code,CP_Ref,Total,Compliant\n'
           '2083-84,Kartik,A-002,A-CP-1,10,9\n2083-84,Mangsir,A-002,A-CP-1,8,8\n')
    audit_service.FAIL_NEXT = True  # the batch audit row fails at the end of the file
    r = upload(h, '/api/perf/import', csv.encode(), 'p.csv')
    audit_service.FAIL_NEXT = False
    assert r.status_code == 500 and r.get_json()['code'] == 'audit_failed'
    assert [tuple(x) for x in perf_rows()] == before, 'no row of the file may remain'
    r = upload(h, '/api/perf/import', csv.encode(), 'p.csv').get_json()
    assert r['added'] == 2 and audits('PERF_IMPORT') == 1
    cnt = dept_db('demo_a').execute("SELECT record_count FROM perf_cache WHERE fy='2083-84'").fetchone()[0]
    assert cnt == 2


def test_import_simple_keeps_same_month_rule_and_rejects_bad_rows(env):
    h = login('heada')  # perf.edit holder: the last row of a month wins
    csv = ('date,emp_code,cp_ref,total,compliant\n'
           '2026-11-20,A-002,A-CP-1,10,5\n2026-11-21,A-002,A-CP-1,4,4\n2026-11-21,NOPE,A-CP-1,1,1\n')
    r = upload(h, '/api/perf/import_simple', csv.encode(), 's.csv').get_json()
    assert r['added'] == 1 and r['replaced'] == 1 and r['rejected'] == 1, r
    row = dept_db('demo_a').execute("SELECT total, compliant FROM perf WHERE emp_code='A-002'").fetchone()
    assert (row['total'], row['compliant']) == (4, 4)
    assert audits('PERF_REPLACE') == 2 and audits('PERF_IMPORT') == 1


def test_row_cap_applies_to_legacy_imports(env, monkeypatch):
    h = login('heada')
    monkeypatch.setenv('MPCP_IMPORT_MAX_ROWS', '1')
    csv = 'date,emp_code,cp_ref,total,compliant\n2026-11-20,A-002,A-CP-1,1,1\n2026-11-21,A-002,A-CP-1,1,1\n'
    r = upload(h, '/api/perf/import_simple', csv.encode(), 's.csv')
    assert r.status_code == 413 and r.get_json()['code'] == 'file_too_large'
    assert perf_rows() == []


# ── a weight is an invariant across rows, not within one (scoring policy 3.4) ──

def _cp_file(*rows):
    return xlsx([['Ref', 'Title', 'MP_Ref', 'Direction', 'Target_Val', 'Tolerance_Pct', 'Weight'],
                 *rows])


def _weights(code='demo_a'):
    db = dept_db(code)
    out = {r['ref']: r['weight'] for r in db.execute(
        "SELECT ref, weight FROM cps WHERE mp_id='mpA1' AND deleted_at IS NULL")}
    db.close()
    return out


def test_an_import_that_leaves_an_mp_off_100_is_refused_whole(env):
    """Every row here is valid on its own. A-MP-1 already totals 100, so adding a
    third CP with a weight of 10 makes 110 and the MP scores nothing — the hole
    this closes is that the rows passed and the import did not."""
    h = login('heada')
    before = _weights()
    r = upload(h, '/api/cps/import_excel',
               _cp_file(['A-CP-9', 'Third CP', 'A-MP-1', 'higher_better', '95', '5', '10']), 'c.xlsx')
    j = r.get_json()
    assert r.status_code == 400 and j['code'] == 'weights_invalid', j
    assert 'A-MP-1' in j['detail'] and 'not 110' in j['detail']
    assert _weights() == before, 'refused whole: nothing was written'


def test_a_third_cp_that_carries_no_weight_is_refused_too(env):
    """Mixing set and unset weights under one MP is not something the policy
    defines, so `resolve_weights` refuses it rather than half-guessing."""
    h = login('heada')
    r = upload(h, '/api/cps/import_excel',
               _cp_file(['A-CP-9', 'Third CP', 'A-MP-1', 'higher_better', '95', '5', None]), 'c.xlsx')
    assert r.status_code == 400 and r.get_json()['code'] == 'weights_invalid'
    assert 'A-CP-9' not in _weights()


def test_an_import_that_rebalances_a_whole_mp_in_one_file_is_accepted(env):
    """The way to add a CP is to say what every weight becomes, in one file: the
    check reads what the MP would really hold, so a file that balances passes."""
    h = login('heada')
    r = upload(h, '/api/cps/import_excel',
               _cp_file(['A-CP-1', 'Demo checking point A1', 'A-MP-1', 'higher_better', '95', '5', '50'],
                        ['A-CP-2', 'Demo checking point A2 (days)', 'A-MP-1', 'lower_better', '3', '0', '30'],
                        ['A-CP-9', 'Third CP', 'A-MP-1', 'higher_better', '95', '5', '20']), 'c.xlsx')
    assert r.status_code == 200, r.get_json()
    assert _weights() == {'A-CP-1': 50.0, 'A-CP-2': 30.0, 'A-CP-9': 20.0}


def test_the_managing_point_a_cp_leaves_is_checked_too(env):
    """Moving a CP away can unbalance the MP it came from, and that MP is in no
    row of the file."""
    db = dept_db('demo_a')
    db.execute("INSERT INTO mps(id,ref,title,target,freq) VALUES('mpA2','A-MP-2','Second MP','100%','Monthly')")
    db.commit()
    db.close()
    h = login('heada')
    r = upload(h, '/api/cps/import_excel',
               _cp_file(['A-CP-2', 'Demo checking point A2 (days)', 'A-MP-2', 'lower_better', '3', '0', '100']),
               'c.xlsx')
    j = r.get_json()
    assert r.status_code == 400 and j['code'] == 'weights_invalid'
    assert 'A-MP-1' in j['detail'], 'the MP it left, which is in no row of the file'
    assert _weights() == {'A-CP-1': 60.0, 'A-CP-2': 40.0}, 'the move was rolled back'
