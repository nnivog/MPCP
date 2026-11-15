"""DM-0: read-only dataset probe (plan T27, C.9, C.10 E9/E12/E23).

Every test runs on the throwaway demo data from conftest (never data/). The probe
is run as a real subprocess so exit codes and stdout are the actual CLI contract."""
import datetime
import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import zipfile

import pytest

from conftest import DATA, ROOT
from services import dataset_rules as R

PROBE = os.path.join(ROOT, 'tools', 'probe_dataset.py')
HEADER = ['Company', 'Doc_No', 'Doc_Line', 'CP_Ref', 'Emp_Code', 'Event_Date', 'Branch_Code', 'Sector_Code',
          'Status', 'Raw_Status', 'Window_From', 'Window_To']
W = ['2026-04-01', '2026-04-30']
CLEAN = [
    ['STPL', 'GDR-1', '10000', 'A-CP-1', 'A-002', '2026-04-15', 'BIR', 'WhBAT', 'C', 'C'] + W,
    ['STPL', 'GDR-1', '10000', 'A-CP-2', 'A-002', '2026-04-16', 'BIR', 'WhBAT', 'PENDING', 'C In Transit'] + W,
    ['stpl', 'GDR-2', '10000', 'a-cp-1', 'a-003', '2026-04-20', 'bir', 'whbat', 'nc', 'NC'] + W,
]


def dept_db():
    return os.path.join(DATA, 'demo_a.db')


def sha(path):
    with open(path, 'rb') as f:
        return hashlib.sha256(f.read()).hexdigest()


@pytest.fixture
def ref(env):
    """demo_a plus one branch, one sector, links for A2, a late owner and a locked FY."""
    c = sqlite3.connect(dept_db())
    c.execute("INSERT INTO locations(id,code,name,type) VALUES('L1','BIR','Birgunj','Office')")
    c.execute("INSERT INTO sectors(id,code,name) VALUES('S1','WhBAT','Warehouse Battery')")
    c.execute("INSERT INTO emp_locations(emp_id,loc_id) VALUES('A2','L1')")
    c.execute("INSERT INTO emp_sectors(emp_id,sector_id) VALUES('A2','S1')")
    c.execute("INSERT INTO cp_assignments(cp_id,emp_id,responsibility,is_primary,valid_from,created_at) "
              "VALUES('cpA2','A1','owner',0,'2026-11-14','2026-11-14')")
    c.execute("INSERT OR REPLACE INTO perf_cache(fy,label,record_count,locked,locked_by,lock_reason) "
              "VALUES('2081-82','FY 2081-82',0,1,'admin_demo','closed')")
    c.commit()
    c.close()
    return env


@pytest.fixture
def definition(tmp_path):
    p = tmp_path / 'def.json'
    p.write_text(json.dumps({'code': 'T_GDR', 'companies': ['STPL'], 'key': 'Doc_No+Doc_Line',
                             'cps': ['A-CP-1', 'A-CP-2'], 'owner_check': 'reject'}), encoding='utf-8')
    return str(p)


def write_csv(path, rows, header=HEADER):
    import csv
    with open(path, 'w', newline='', encoding='utf-8') as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)
    return str(path)


def run(*args, extra_env=None):
    e = dict(os.environ, MPCP_DATA_DIR=DATA, PYTHONIOENCODING='utf-8')
    e.update(extra_env or {})
    p = subprocess.run([sys.executable, PROBE, *args], cwd=ROOT, env=e, capture_output=True, text=True,
                       encoding='utf-8', timeout=120)
    return p.returncode, p.stdout, p.stderr


def run_json(*args, **kw):
    rc, out, err = run(*args, '--json', **kw)
    return rc, json.loads(out.strip().splitlines()[-1]), err


def test_clean_csv_exits_0_and_never_writes(ref, definition, tmp_path):
    f = write_csv(tmp_path / 'clean.csv', CLEAN)
    before = sha(dept_db())
    rc, out, err = run_json(f, '--definition', definition, '--dept', 'demo_a', '--strict')
    assert rc == 0, err
    assert out['ok'] is True and out['rows'] == 3 and out['rows_rejected'] == 0
    assert out['rejects'] == {} and out['duplicates'] == []
    assert out['event_date'] == {'min': '2026-04-15', 'max': '2026-04-20'}
    assert out['window'] == {'from': '2026-04-01', 'to': '2026-04-30'}
    # A-003 owns A-CP-1 but is not linked to BIR / WhBAT: a warning, the row still counts
    assert out['warnings'].get('emp_not_linked_branch') == 1
    assert sha(dept_db()) == before, 'the probe must not change the department DB'
    assert not os.path.exists(dept_db() + '-journal')


def test_every_reject_reason_is_reported_with_strict_exit_3(ref, definition, tmp_path):
    bad = CLEAN + [
        ['STPL', 'GDR-1', '10000', 'A-CP-1', 'A-002', '2026-04-15', 'BIR', 'WhBAT', 'C', 'C'] + W,      # duplicate
        ['STPL', 'GDR-3', '1', 'A-CP-1', 'A-002', '2026-04-15', 'BIR', 'WhBAT', 'C Partially', 'x'] + W,  # status
        ['STPL', 'GDR-4', '1', 'A-CP-1', 'A-002', '2026-04-15', 'KTM', 'WhBAT', 'C', 'C'] + W,         # branch
        ['STPL', 'GDR-5', '1', 'A-CP-1', 'A-002', '2026-04-15', 'BIR', 'WhXX', 'C', 'C'] + W,          # sector
        ['STPL', 'GDR-6', '1', 'A-CP-1', 'Z-999', '2026-04-15', 'BIR', 'WhBAT', 'C', 'C'] + W,         # emp
        ['STPL', 'GDR-7', '1', 'A-CP-2', 'A-001', '2026-04-15', 'BIR', 'WhBAT', 'C', 'C'] + W,         # owner later
        ['SAP', 'GDR-8', '1', 'A-CP-1', 'A-002', '2026-04-15', 'BIR', 'WhBAT', 'C', 'C'] + W,          # company
        ['STPL', 'GDR-9', '1', 'B-CP-9', 'A-002', '2026-04-15', 'BIR', 'WhBAT', 'C', 'C'] + W,         # cp link
        ['STPL', 'GDR-10', '1', 'A-CP-1', 'A-002', '15/04/2026', 'BIR', 'WhBAT', 'C', 'C'] + W,        # date text
        ['STPL', 'GDR-11', '1', 'A-CP-1', 'A-002', '2025-01-15', 'BIR', 'WhBAT', 'C', 'C'] + W,        # locked FY
        ['STPL', '', '1', 'A-CP-1', 'A-002', '2026-04-15', 'BIR', 'WhBAT', 'C', 'C'] + W,              # key
    ]
    f = write_csv(tmp_path / 'bad.csv', bad)
    rc, out, err = run_json(f, '--definition', definition, '--dept', 'demo_a', '--strict')
    assert rc == 3
    rj = out['rejects']
    for code in ('duplicate_key', 'invalid_status', 'unknown_branch', 'unknown_sector', 'unknown_emp',
                 'not_owner_on_date', 'company_not_allowed', 'cp_not_linked', 'date_format', 'fy_locked',
                 'missing_key'):
        assert code in rj, code
    assert rj['invalid_status'] == {'C Partially': 1}  # shown as the report wrote it
    assert rj['unknown_branch'] == {'KTM': 1}
    assert rj['fy_locked'] == {'2081-82': 1}
    assert out['duplicates'][0]['rows'] == [2, 5]
    assert out['owner_gaps'] == [{'emp': 'A-001', 'cp': 'A-CP-2', 'earliest': '2026-04-15', 'rows': 1}]
    assert set(out) >= {'rows', 'duplicates', 'rejects', 'owner_gaps'}
    # without --strict the findings are reported but the exit code is 0
    rc2, out2, _ = run_json(f, '--definition', definition, '--dept', 'demo_a')
    assert rc2 == 0 and out2['ok'] is False
    # text output names the fix for each reason
    rc3, text, _ = run(f, '--definition', definition, '--dept', 'demo_a')
    assert 'fix: add the code in Locations' in text and 'Owner gap: A-001 on A-CP-2' in text


def test_owner_check_warn_turns_owner_gaps_into_warnings(ref, tmp_path):
    d = tmp_path / 'warn.json'
    d.write_text(json.dumps({'companies': ['STPL'], 'cps': ['A-CP-2'], 'owner_check': 'warn'}), encoding='utf-8')
    f = write_csv(tmp_path / 'w.csv', [['STPL', 'G', '1', 'A-CP-2', 'A-001', '2026-04-15', 'BIR', 'WhBAT', 'C', 'C'] + W])
    rc, out, _ = run_json(f, '--definition', str(d), '--dept', 'demo_a', '--strict')
    assert rc == 0 and out['warnings'].get('not_owner_on_date') == 1 and out['owner_gaps']


def make_xlsx(path, rows, header=HEADER, with_range=True, line_as_float=True):
    import openpyxl
    from openpyxl.worksheet.table import Table
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = 'Data'
    ws.append(header)
    for r in rows:
        r = list(r)
        r[2] = float(r[2]) if line_as_float and r[2] else r[2]
        r[5] = datetime.datetime.fromisoformat(r[5]) if r[5][:4].isdigit() and '-' in r[5] else r[5]
        ws.append(r)
    from openpyxl.utils import get_column_letter
    ws.add_table(Table(displayName='MPCP_STPL_GDR', ref=f'A1:{get_column_letter(len(header))}{len(rows) + 1}'))
    if with_range:
        rr = wb.create_sheet('Report Range')
        rr.append(['StartDate', 'EndDate'])
        rr.append([datetime.datetime(2026, 4, 1), datetime.datetime(2026, 4, 30)])
        rr.add_table(Table(displayName='ReportRange', ref='A1:B2'))
    wb.save(path)
    return str(path)


def test_xlsx_table_read_by_name_gives_same_keys_as_csv(ref, definition, tmp_path):
    x = make_xlsx(tmp_path / 'gdr.xlsx', CLEAN)
    rc, out, err = run_json(x, '--table', 'MPCP_STPL_GDR', '--definition', definition, '--dept', 'demo_a',
                            '--strict')
    assert rc == 0, err
    assert out['rows'] == 3 and out['source'] == 'table MPCP_STPL_GDR on sheet Data'
    # one data table plus ReportRange: the probe picks the data table without --table
    rc2, out2, _ = run_json(x, '--definition', definition, '--dept', 'demo_a', '--strict')
    assert rc2 == 0 and out2['rows'] == 3
    # Excel number 10000.0 / date cell and CSV text "10000" / "2026-04-15" give the same key (E9)
    assert R.record_key('STPL', 'GDR-1', 10000.0, 'A-CP-1') == R.record_key('stpl ', 'GDR-1', '10000', 'a-cp-1')
    assert R.canon(datetime.datetime(2026, 4, 15, 9, 30)) == '2026-04-15'


def test_window_falls_back_to_report_range_table(ref, definition, tmp_path):
    hdr = HEADER[:10]
    rows = [r[:10] for r in CLEAN]
    x = make_xlsx(tmp_path / 'nowin.xlsx', rows, header=hdr)
    rc, out, err = run_json(x, '--table', 'MPCP_STPL_GDR', '--definition', definition, '--dept', 'demo_a')
    assert rc == 0, err
    assert out['window'] == {'from': '2026-04-01', 'to': '2026-04-30'}


def test_data_model_only_workbook_is_explained(ref, definition, tmp_path):
    x = make_xlsx(tmp_path / 'model.xlsx', CLEAN)
    import openpyxl
    wb = openpyxl.load_workbook(x)
    del wb['Data'].tables['MPCP_STPL_GDR']
    wb.save(x)
    with zipfile.ZipFile(x, 'a') as zf:
        zf.writestr('xl/model/item.data', b'\0' * 1024)
    rc, out, err = run_json(x, '--table', 'Report_STPL_GDR', '--definition', definition)
    assert rc == 1 and out['code'] == 'data_model_only'
    assert 'Excel Data Model' in out['message']


def test_part_size_limit_is_enforced_while_streaming(ref, definition, tmp_path):
    rows = [['STPL', f'GDR-{i}', str(i), 'A-CP-1', 'A-002', '2026-04-15', 'BIR', 'WhBAT', 'C', f'label {i}'] + W
            for i in range(9000)]
    x = make_xlsx(tmp_path / 'big.xlsx', rows)
    rc, out, err = run_json(x, '--table', 'MPCP_STPL_GDR', '--definition', definition,
                            extra_env={'MPCP_IMPORT_PART_MAX_MB': '1'})
    assert rc == 1 and out['code'] == 'file_too_large'
    assert out['details']['env_var'] in ('MPCP_IMPORT_PART_MAX_MB', 'MPCP_IMPORT_MAX_RATIO')
    rc2, out2, _ = run_json(x, '--table', 'MPCP_STPL_GDR', '--definition', definition,
                            extra_env={'MPCP_IMPORT_MAX_ROWS': '100'})
    assert rc2 == 1 and out2['details']['env_var'] == 'MPCP_IMPORT_MAX_ROWS'


def test_renamed_non_zip_is_file_type(definition, tmp_path):
    p = tmp_path / 'fake.xlsx'
    p.write_text('not a workbook', encoding='utf-8')
    rc, out, _ = run_json(str(p), '--definition', definition)
    assert rc == 1 and out['code'] == 'file_type'


def test_missing_column_is_structure_changed_even_without_strict(definition, tmp_path):
    hdr = [h for h in HEADER if h != 'Status']
    f = write_csv(tmp_path / 's.csv', [r[:8] + r[9:] for r in CLEAN], header=hdr)
    rc, out, _ = run_json(f, '--definition', definition)
    assert rc == 3 and out['structure']['missing'] == ['Status']


def test_inconsistent_window_columns(definition, tmp_path):
    rows = [list(r) for r in CLEAN]
    rows[1][10] = '2026-03-01'
    f = write_csv(tmp_path / 'win.csv', rows)
    rc, out, _ = run_json(f, '--definition', definition, '--strict')
    assert rc == 3 and out['file_findings'][0]['code'] == 'window_inconsistent'


def test_usage_errors_exit_2(tmp_path):
    f = write_csv(tmp_path / 'u.csv', CLEAN)
    assert run(f)[0] == 2                                          # no definition
    assert run(f, '--key', 'Doc_No', '--companies', 'STPL', '--cps', 'A-CP-1', '--dept', '../master')[0] == 2


def test_inline_definition_without_db(tmp_path):
    f = write_csv(tmp_path / 'i.csv', CLEAN)
    rc, out, _ = run_json(f, '--key', 'Doc_No+Doc_Line', '--companies', 'STPL', '--cps', 'A-CP-1,A-CP-2', '--strict')
    assert rc == 0 and out['db_checks'] is False


def test_record_rules():
    assert R.record_key('A|1', '2', '', 'X') != R.record_key('A', '1|2', '', 'X')
    assert R.parse_date('2026-04-15T10:00:00') == (datetime.date(2026, 4, 15), None)
    assert R.parse_date('1753-01-01') == (None, 'missing_date')
    assert R.parse_date(46000) == (None, 'date_format')
    assert R.parse_date('15/04/2026') == (None, 'date_format')
    assert R.parse_date('15/04/2026', '%d/%m/%Y') == (datetime.date(2026, 4, 15), None)
    assert R.norm_status(' nc ') == 'NC' and R.norm_status('C Pending') is None
    assert R.canon('  ＧＤＲ ') == R.canon('ＧＤＲ')
