"""0001: the full current schema baseline (idempotent).

CREATE TABLE IF NOT EXISTS for every table, plus ADD COLUMN only for columns
missing in that DB. This brings older files (for example salesmarketing.db,
which lacks perf.entry_date and employees.photo) current. On an already
current DB it changes nothing and is just recorded as applied. It replaces the
never-called init_db(), the runtime CREATE TABLE calls in the routes, and
_ensure_mpcp_status_columns().
"""
import random
import string

from database.migrations import add_columns, has_table, run_all

ID = 1
NAME = 'baseline'

MASTER_TABLES = [
    """CREATE TABLE IF NOT EXISTS departments(
      id TEXT PRIMARY KEY, code TEXT UNIQUE NOT NULL, name TEXT NOT NULL,
      active INTEGER DEFAULT 1, created_at TEXT DEFAULT '')""",
    """CREATE TABLE IF NOT EXISTS users(
      id TEXT PRIMARY KEY, username TEXT UNIQUE NOT NULL, password_hash TEXT NOT NULL,
      full_name TEXT NOT NULL, role TEXT NOT NULL DEFAULT 'user', dept_code TEXT DEFAULT NULL,
      emp_code TEXT DEFAULT '', active INTEGER DEFAULT 1, created_at TEXT DEFAULT '')""",
    """CREATE TABLE IF NOT EXISTS masters(
      id TEXT PRIMARY KEY, category TEXT NOT NULL, value TEXT NOT NULL, label TEXT DEFAULT '',
      sort_order INTEGER DEFAULT 0, active INTEGER DEFAULT 1, UNIQUE(category, value))""",
    """CREATE TABLE IF NOT EXISTS audit_log(
      id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, actor_id TEXT, actor_name TEXT,
      action TEXT NOT NULL, target_type TEXT, target_id TEXT, detail TEXT, ip TEXT)""",
    """CREATE TABLE IF NOT EXISTS tab_permissions(
      role TEXT NOT NULL, tab TEXT NOT NULL, visible INTEGER DEFAULT 1,
      can_write INTEGER DEFAULT 1, can_delete INTEGER DEFAULT 0, PRIMARY KEY(role, tab))""",
]

DEPT_TABLES = [
    """CREATE TABLE IF NOT EXISTS employees(
      id TEXT PRIMARY KEY, emp_code TEXT UNIQUE, name TEXT NOT NULL, role TEXT DEFAULT '',
      level INTEGER DEFAULT 3, dept TEXT DEFAULT 'Ops', manager_id TEXT, email TEXT DEFAULT '',
      photo TEXT DEFAULT '')""",
    """CREATE TABLE IF NOT EXISTS mps(
      id TEXT PRIMARY KEY, ref TEXT NOT NULL, title TEXT NOT NULL, target TEXT DEFAULT '',
      freq TEXT DEFAULT 'Monthly', kpi_c INTEGER DEFAULT 0, kpi_nc INTEGER DEFAULT 0,
      kpi_total INTEGER DEFAULT 0, status TEXT DEFAULT 'active')""",
    "CREATE TABLE IF NOT EXISTS mp_owners(mp_id TEXT, emp_id TEXT, PRIMARY KEY(mp_id,emp_id))",
    """CREATE TABLE IF NOT EXISTS cps(
      id TEXT PRIMARY KEY, ref TEXT NOT NULL, title TEXT NOT NULL, target TEXT DEFAULT '',
      freq TEXT DEFAULT 'Daily', source TEXT DEFAULT '', mp_id TEXT DEFAULT '',
      status TEXT DEFAULT 'active')""",
    "CREATE TABLE IF NOT EXISTS cp_owners(cp_id TEXT, emp_id TEXT, PRIMARY KEY(cp_id,emp_id))",
    """CREATE TABLE IF NOT EXISTS roles(
      id TEXT PRIMARY KEY, code TEXT NOT NULL, name TEXT NOT NULL, description TEXT DEFAULT '',
      color TEXT DEFAULT '#1d4ed8', status TEXT DEFAULT 'active')""",
    "CREATE TABLE IF NOT EXISTS role_mps(role_id TEXT, mp_id TEXT, PRIMARY KEY(role_id,mp_id))",
    "CREATE TABLE IF NOT EXISTS role_cps(role_id TEXT, cp_id TEXT, PRIMARY KEY(role_id,cp_id))",
    "CREATE TABLE IF NOT EXISTS emp_roles(emp_id TEXT, role_id TEXT, PRIMARY KEY(emp_id,role_id))",
    "CREATE TABLE IF NOT EXISTS emp_mps(emp_id TEXT, mp_id TEXT, PRIMARY KEY(emp_id,mp_id))",
    "CREATE TABLE IF NOT EXISTS emp_cps(emp_id TEXT, cp_id TEXT, PRIMARY KEY(emp_id,cp_id))",
    """CREATE TABLE IF NOT EXISTS perf(
      id TEXT PRIMARY KEY, fy TEXT NOT NULL, bs_month TEXT NOT NULL, quarter TEXT DEFAULT 'Q1',
      emp_id TEXT DEFAULT '', emp_code TEXT DEFAULT '', mp_ref TEXT DEFAULT '', cp_ref TEXT DEFAULT '',
      metric TEXT DEFAULT '', total INTEGER DEFAULT 0, compliant INTEGER DEFAULT 0,
      non_compliant INTEGER DEFAULT 0, pct_compliant REAL DEFAULT 0, pct_nc REAL DEFAULT 0,
      target_val REAL DEFAULT 0, actual_val REAL DEFAULT 0, unit TEXT DEFAULT '%',
      status TEXT DEFAULT 'C', notes TEXT DEFAULT '', entry_date TEXT DEFAULT '')""",
    """CREATE TABLE IF NOT EXISTS emp_sectors(
      emp_id TEXT NOT NULL, sector_id TEXT NOT NULL, is_primary INTEGER DEFAULT 0,
      PRIMARY KEY(emp_id,sector_id))""",
    """CREATE TABLE IF NOT EXISTS emp_locations(
      emp_id TEXT NOT NULL, loc_id TEXT NOT NULL, is_primary INTEGER DEFAULT 0,
      PRIMARY KEY(emp_id,loc_id))""",
    """CREATE TABLE IF NOT EXISTS perf_cache(
      fy TEXT PRIMARY KEY, label TEXT NOT NULL, record_count INTEGER DEFAULT 0,
      created_at TEXT, updated_at TEXT, locked INTEGER DEFAULT 0)""",
    """CREATE TABLE IF NOT EXISTS sectors(
      id TEXT PRIMARY KEY, code TEXT NOT NULL, name TEXT NOT NULL, description TEXT DEFAULT '',
      color TEXT DEFAULT '#475569', sort_order INTEGER DEFAULT 0)""",
    """CREATE TABLE IF NOT EXISTS locations(
      id TEXT PRIMARY KEY, code TEXT UNIQUE NOT NULL, name TEXT NOT NULL, address TEXT DEFAULT '',
      type TEXT DEFAULT 'Branch', dept TEXT DEFAULT 'Ops', active INTEGER DEFAULT 1)""",
    "CREATE TABLE IF NOT EXISTS location_employees(loc_id TEXT, emp_id TEXT, PRIMARY KEY(loc_id, emp_id))",
    """CREATE TABLE IF NOT EXISTS dashboard_layouts(
      id TEXT PRIMARY KEY, name TEXT NOT NULL, user TEXT DEFAULT 'default',
      layout_json TEXT DEFAULT '[]', created_at TEXT, updated_at TEXT)""",
]

CASCADE_TABLE = """CREATE TABLE IF NOT EXISTS {name}(
  id TEXT PRIMARY KEY, superior_emp_id TEXT NOT NULL DEFAULT '', superior_cp_id TEXT NOT NULL DEFAULT '',
  subordinate_emp_id TEXT NOT NULL DEFAULT '', subordinate_mp_id TEXT DEFAULT '',
  auto_created INTEGER DEFAULT 0, created_at TEXT DEFAULT '')"""

TABS = ['dashboard', 'team', 'master', 'data', 'entry', 'reports', 'mpcp', 'org']
TAB_DEFAULTS = {
    'master_admin': (1, 1, 1), 'dept_admin': (1, 1, 1),
    'moderator': (1, 1, 0), 'user': (1, 0, 0),
}
TAB_HIDDEN = {'moderator': ['master', 'org'], 'user': ['master', 'org', 'data']}

MASTER_DEFAULTS = [
    ('frequency', 'Daily', 'Daily', 1), ('frequency', 'Weekly', 'Weekly', 2),
    ('frequency', 'Fortnightly', 'Fortnightly', 3), ('frequency', 'Monthly', 'Monthly', 4),
    ('frequency', 'Quarterly', 'Quarterly', 5),
    ('unit', '%', 'Percentage', 1), ('unit', 'Days', 'Days', 2), ('unit', 'Hours', 'Hours', 3),
    ('unit', 'Nos', 'Numbers', 4), ('unit', 'Amt', 'Amount', 5), ('unit', 'Units', 'Units', 6),
    ('unit', 'Visits', 'Visits', 7),
    ('emp_level', '1', 'Head of Department', 1), ('emp_level', '2', 'Team Lead / Manager', 2),
    ('emp_level', '3', 'Operations Staff', 3),
    ('cp_source', '', 'General', 1), ('cp_source', 'System', 'System', 2),
    ('cp_source', 'Manual', 'Manual', 3), ('cp_source', 'Check/System', 'Check/System', 4),
    ('location_type', 'Branch', 'Branch', 1), ('location_type', 'Office', 'Office', 2),
    ('location_type', 'Warehouse', 'Warehouse', 3), ('location_type', 'Workshop', 'Workshop', 4),
]


def _uid():
    return ''.join(random.choices(string.ascii_lowercase + string.digits, k=8))


def master(conn, ctx):
    run_all(conn, MASTER_TABLES)
    ensure_like(conn, MASTER_TABLES)
    add_columns(conn, 'users', [('emp_code', "TEXT DEFAULT ''"), ('created_at', "TEXT DEFAULT ''")])
    if conn.execute('SELECT COUNT(*) FROM tab_permissions').fetchone()[0] == 0:
        for role, (vis, w, dele) in TAB_DEFAULTS.items():
            for tab in TABS:
                v = 0 if tab in TAB_HIDDEN.get(role, []) else vis
                w_ = 1 if tab == 'entry' else w  # everyone may enter results (as the live data has)
                conn.execute('INSERT INTO tab_permissions(role,tab,visible,can_write,can_delete) '
                             'VALUES(?,?,?,?,?)', (role, tab, v, w_, dele))
    # Older files lack the 'entry' tab rows (the former ad-hoc migration).
    for role, w in (('master_admin', 1), ('dept_admin', 1), ('moderator', 1), ('user', 1)):
        conn.execute('INSERT OR IGNORE INTO tab_permissions(role,tab,visible,can_write,can_delete) '
                     'VALUES(?,?,?,?,?)', (role, 'entry', 1, w, 1 if role in ('master_admin', 'dept_admin') else 0))
    if conn.execute('SELECT COUNT(*) FROM masters').fetchone()[0] == 0:
        for cat, val, lbl, srt in MASTER_DEFAULTS:
            conn.execute('INSERT OR IGNORE INTO masters(id,category,value,label,sort_order) VALUES(?,?,?,?,?)',
                         (_uid(), cat, val, lbl, srt))


def ensure_like(conn, create_sqls):
    """Add every column a legacy table lacks compared with its CREATE statement,
    using the declared default (NOT NULL columns without a default get '')."""
    import re
    import sqlite3
    mem = sqlite3.connect(':memory:')
    for sql in create_sqls:
        mem.execute(sql)
        name = re.search(r'EXISTS\s+(\w+)', sql).group(1)
        have = {r[1] for r in conn.execute(f'PRAGMA table_info("{name}")')}
        for _, col, typ, notnull, dflt, pk in mem.execute(f'PRAGMA table_info("{name}")'):
            if col in have or pk:
                continue
            default = dflt if dflt is not None else ("''" if notnull else None)
            ddl = f'{col} {typ}' + (f' DEFAULT {default}' if default is not None else '')
            conn.execute(f'ALTER TABLE "{name}" ADD COLUMN {ddl}')
    mem.close()


def department(conn, ctx):
    _legacy_cascade(conn)
    run_all(conn, DEPT_TABLES)
    conn.execute(CASCADE_TABLE.format(name='cascade_links'))
    ensure_like(conn, DEPT_TABLES + [CASCADE_TABLE.format(name='cascade_links')])
    add_columns(conn, 'perf', [
        ('quarter', "TEXT DEFAULT 'Q1'"), ('emp_id', "TEXT DEFAULT ''"), ('emp_code', "TEXT DEFAULT ''"),
        ('mp_ref', "TEXT DEFAULT ''"), ('metric', "TEXT DEFAULT ''"),
        ('non_compliant', 'INTEGER DEFAULT 0'), ('pct_nc', 'REAL DEFAULT 0'),
        ('target_val', 'REAL DEFAULT 0'), ('actual_val', 'REAL DEFAULT 0'), ('unit', "TEXT DEFAULT '%'"),
        ('status', "TEXT DEFAULT 'C'"), ('notes', "TEXT DEFAULT ''"), ('entry_date', "TEXT DEFAULT ''"),
    ])
    add_columns(conn, 'perf_cache', [('locked', 'INTEGER DEFAULT 0')])
    add_columns(conn, 'employees', [('email', "TEXT DEFAULT ''"), ('photo', "TEXT DEFAULT ''")])
    add_columns(conn, 'cps', [('source', "TEXT DEFAULT ''"), ('mp_id', "TEXT DEFAULT ''"),
                              ('status', "TEXT DEFAULT 'active'")])
    add_columns(conn, 'mps', [('status', "TEXT DEFAULT 'active'")])
    add_columns(conn, 'roles', [('status', "TEXT DEFAULT 'active'")])
    add_columns(conn, 'locations', [('dept', "TEXT DEFAULT 'Ops'"), ('active', 'INTEGER DEFAULT 1')])
    add_columns(conn, 'dashboard_layouts', [('layout_json', "TEXT DEFAULT '[]'")])
    add_columns(conn, 'cascade_links', [('subordinate_mp_id', "TEXT DEFAULT ''"),
                                        ('auto_created', 'INTEGER DEFAULT 0'),
                                        ('created_at', "TEXT DEFAULT ''")])


def _legacy_cascade(conn):
    """Old DBs may name cascade_links columns parent_/child_ or sup_/sub_.
    Rebuild with the current names, preserving every row."""
    if not has_table(conn, 'cascade_links'):
        return
    cols = {r[1] for r in conn.execute('PRAGMA table_info(cascade_links)')}
    if 'superior_emp_id' in cols:
        return

    def pick(*names, default="''"):
        return next((n for n in names if n in cols), default)

    conn.execute(CASCADE_TABLE.format(name='cascade_links_new'))
    conn.execute(f"""INSERT INTO cascade_links_new
        (id, superior_emp_id, superior_cp_id, subordinate_emp_id, subordinate_mp_id, auto_created, created_at)
        SELECT id, {pick('parent_emp_id', 'sup_emp_id')}, {pick('parent_cp_id', 'sup_cp_id')},
               {pick('child_emp_id', 'sub_emp_id')}, {pick('child_mp_id', 'sub_mp_id')},
               {pick('auto_created', default='0')}, {pick('created_at')}
        FROM cascade_links""")
    before = conn.execute('SELECT COUNT(*) FROM cascade_links').fetchone()[0]
    after = conn.execute('SELECT COUNT(*) FROM cascade_links_new').fetchone()[0]
    if before != after:
        raise RuntimeError(f'cascade_links rebuild row count {before} != {after}')
    conn.execute('DROP TABLE cascade_links')
    conn.execute('ALTER TABLE cascade_links_new RENAME TO cascade_links')
