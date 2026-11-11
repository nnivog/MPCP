"""0003: stable keys, soft deletes, period keys, FY lock metadata (plan 1.2 / 1.8 / 1.9 / 1.10).

Department DBs
  * deleted_at / deleted_by on mps, cps, employees. employees is rebuilt (its
    table-level UNIQUE(emp_code) cannot become partial any other way), ids kept,
    following SQLite's documented table-rebuild procedure; row count and the
    id-set checksum are asserted before commit.
  * Partial unique indexes: mps(ref), cps(ref), employees(emp_code) where
    deleted_at IS NULL, so a deleted code or ref can be reused.
  * perf: '' emp_id becomes NULL; new cp_id, mp_id, period_key backfilled;
    UNIQUE(emp_id, cp_id, period_key). Stored fy/bs_month are kept exactly as
    recorded; rows whose entry_date disagrees, or whose refs do not resolve,
    are listed in migration_report for an owner decision (OD11).
  * perf_cache lock metadata; idempotency_keys; migration_report.
  * A duplicate pre-check aborts the migration and writes a CSV report instead
    of merging anything.
Master DB
  * users.employee_id / person_id; richer audit_log columns and an index on ts;
    persons registry; departments.deactivated_at.
"""
import datetime
import hashlib

from database.migrations import add_columns, has_table
from services import calendar_service as cal

ID = 3
NAME = 'integrity'

EMP_COLS = [('id', 'TEXT PRIMARY KEY'), ('emp_code', 'TEXT'), ('name', 'TEXT NOT NULL'),
            ('role', "TEXT DEFAULT ''"), ('level', 'INTEGER DEFAULT 3'), ('dept', "TEXT DEFAULT 'Ops'"),
            ('manager_id', 'TEXT'), ('email', "TEXT DEFAULT ''"), ('photo', "TEXT DEFAULT ''"),
            ('deleted_at', 'TEXT'), ('deleted_by', 'TEXT'), ('person_id', 'TEXT')]


def master(conn, ctx):
    add_columns(conn, 'users', [('employee_id', 'TEXT'), ('person_id', 'TEXT')])
    add_columns(conn, 'audit_log', [('dept_code', "TEXT DEFAULT ''"), ('entity', "TEXT DEFAULT ''"),
                                    ('old_value', 'TEXT'), ('new_value', 'TEXT'),
                                    ('reason', "TEXT DEFAULT ''"), ('request_id', "TEXT DEFAULT ''")])
    conn.execute('CREATE INDEX IF NOT EXISTS idx_audit_log_ts ON audit_log(ts)')
    add_columns(conn, 'departments', [('deactivated_at', 'TEXT')])
    conn.execute("""CREATE TABLE IF NOT EXISTS persons(
        id TEXT PRIMARY KEY, emp_code TEXT, name TEXT DEFAULT '', current_dept TEXT,
        current_emp_id TEXT, created_at TEXT DEFAULT '')""")


def _emp_key(conn):
    if has_table(conn, 'employees'):
        return {r['emp_code']: r['id'] for r in conn.execute(
            "SELECT id, emp_code FROM employees WHERE emp_code IS NOT NULL AND emp_code<>''")}
    return {}


def precheck_department(conn):
    problems = []
    for table, col in (('mps', 'ref'), ('cps', 'ref'), ('employees', 'emp_code')):
        if not has_table(conn, table):
            continue
        for r in conn.execute(f"""SELECT {col} v, COUNT(*) n, GROUP_CONCAT(id) ids FROM {table}
                                  WHERE {col} IS NOT NULL AND {col}<>'' GROUP BY {col} HAVING n>1"""):
            problems.append({'table': table, 'column': col, 'value': r['v'], 'count': r['n'], 'ids': r['ids']})
    if has_table(conn, 'perf') and has_table(conn, 'cps'):
        cps = {r['ref']: r['id'] for r in conn.execute('SELECT id, ref FROM cps')}
        emps = _emp_key(conn)
        seen = {}
        for r in conn.execute('SELECT id, fy, bs_month, emp_id, emp_code, cp_ref FROM perf'):
            month = cal.norm_month(r['bs_month'])
            eid = r['emp_id'] or emps.get(r['emp_code'])
            cid = cps.get(r['cp_ref'])
            if not (month and eid and cid):
                continue
            k = (eid, cid, cal.period_key(r['fy'], month))
            seen.setdefault(k, []).append(r['id'])
        for k, ids in seen.items():
            if len(ids) > 1:
                problems.append({'table': 'perf', 'column': 'emp_id,cp_id,period_key',
                                 'value': '|'.join(k), 'count': len(ids), 'ids': ','.join(ids)})
    return problems


def _id_checksum(conn, table):
    ids = sorted(r[0] for r in conn.execute(f'SELECT id FROM {table}'))
    return len(ids), hashlib.sha256('\n'.join(ids).encode()).hexdigest()


def _rebuild_employees(conn):
    have = [r[1] for r in conn.execute('PRAGMA table_info(employees)')]
    known = [c for c, _ in EMP_COLS]
    extra = [c for c in have if c not in known]
    ddl = ', '.join(f'{c} {t}' for c, t in EMP_COLS) + ''.join(f', {c} TEXT' for c in extra)
    side = [r[0] for r in conn.execute(
        "SELECT sql FROM sqlite_master WHERE tbl_name='employees' AND type IN ('index','trigger') AND sql IS NOT NULL")]
    before = _id_checksum(conn, 'employees')
    conn.execute(f'CREATE TABLE employees_new({ddl})')
    copy = [c for c in have]
    cols = ', '.join(copy)
    conn.execute(f'INSERT INTO employees_new({cols}) SELECT {cols} FROM employees')
    conn.execute('DROP TABLE employees')
    conn.execute('ALTER TABLE employees_new RENAME TO employees')
    for sql in side:
        conn.execute(sql)
    after = _id_checksum(conn, 'employees')
    if before != after:
        raise RuntimeError(f'employees rebuild changed rows: {before} -> {after}')


def department(conn, ctx):
    now = datetime.datetime.now().isoformat(timespec='seconds')
    conn.execute("""CREATE TABLE IF NOT EXISTS migration_report(
        id INTEGER PRIMARY KEY AUTOINCREMENT, migration INTEGER, table_name TEXT, row_id TEXT,
        issue TEXT, detail TEXT, created_at TEXT)""")

    def report(table, row_id, issue, detail):
        conn.execute('INSERT INTO migration_report(migration,table_name,row_id,issue,detail,created_at) '
                     'VALUES(?,?,?,?,?,?)', (ID, table, row_id, issue, detail, now))

    # soft deletes
    add_columns(conn, 'mps', [('deleted_at', 'TEXT'), ('deleted_by', 'TEXT')])
    add_columns(conn, 'cps', [('deleted_at', 'TEXT'), ('deleted_by', 'TEXT')])
    add_columns(conn, 'cascade_links', [('active', 'INTEGER DEFAULT 1')])
    _rebuild_employees(conn)
    conn.execute("UPDATE employees SET emp_code=NULL WHERE emp_code=''")
    conn.execute('CREATE UNIQUE INDEX IF NOT EXISTS ux_employees_code ON employees(emp_code) '
                 'WHERE deleted_at IS NULL AND emp_code IS NOT NULL')
    conn.execute('CREATE UNIQUE INDEX IF NOT EXISTS ux_mps_ref ON mps(ref) WHERE deleted_at IS NULL')
    conn.execute('CREATE UNIQUE INDEX IF NOT EXISTS ux_cps_ref ON cps(ref) WHERE deleted_at IS NULL')

    # performance keys
    add_columns(conn, 'perf', [('cp_id', 'TEXT'), ('mp_id', 'TEXT'), ('period_key', 'TEXT')])
    conn.execute("UPDATE perf SET emp_id=NULL WHERE emp_id=''")
    cps = {r['ref']: r['id'] for r in conn.execute('SELECT id, ref FROM cps')}
    mps = {r['ref']: r['id'] for r in conn.execute('SELECT id, ref FROM mps')}
    emps = _emp_key(conn)
    rows = conn.execute('SELECT id, fy, bs_month, emp_id, emp_code, cp_ref, mp_ref, entry_date FROM perf').fetchall()
    for r in rows:
        month = cal.norm_month(r['bs_month'])
        eid = r['emp_id'] or emps.get(r['emp_code'])
        cid = cps.get(r['cp_ref'])
        pkey = cal.period_key(r['fy'], month) if (month and cal.valid_fy(r['fy'])) else None
        conn.execute('UPDATE perf SET emp_id=?, cp_id=?, mp_id=?, period_key=? WHERE id=?',
                     (eid, cid, mps.get(r['mp_ref']), pkey, r['id']))
        if not eid:
            report('perf', r['id'], 'emp_unresolved', f"emp_code '{r['emp_code']}' does not resolve")
        if not cid:
            report('perf', r['id'], 'cp_unresolved', f"cp_ref '{r['cp_ref']}' does not resolve")
        if not pkey:
            report('perf', r['id'], 'period_invalid', f"fy '{r['fy']}' / month '{r['bs_month']}'")
        if r['entry_date']:
            try:
                conv = cal.ad_to_bs(r['entry_date'])
                if month and (conv['fy'], conv['bs_month']) != (r['fy'], month):
                    report('perf', r['id'], 'month_mismatch',
                           f"stored {month} {r['fy']}; entry_date {r['entry_date']} is {conv['bs_month']} {conv['fy']}")
            except Exception as e:  # noqa: BLE001 - reported, not fatal
                report('perf', r['id'], 'entry_date_invalid', str(e))
    conn.execute('CREATE UNIQUE INDEX IF NOT EXISTS ux_perf_key ON perf(emp_id, cp_id, period_key)')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_perf_fy ON perf(fy)')

    add_columns(conn, 'perf_cache', [('locked_by', "TEXT DEFAULT ''"), ('locked_at', "TEXT DEFAULT ''"),
                                     ('lock_reason', "TEXT DEFAULT ''")])
    conn.execute("""CREATE TABLE IF NOT EXISTS fy_lock_history(
        id INTEGER PRIMARY KEY AUTOINCREMENT, fy TEXT NOT NULL, locked INTEGER NOT NULL,
        by_user TEXT, at TEXT, reason TEXT)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS idempotency_keys(
        user_id TEXT NOT NULL, key TEXT NOT NULL, body_sha256 TEXT NOT NULL,
        response_json TEXT NOT NULL, created_at TEXT NOT NULL, UNIQUE(user_id, key))""")
