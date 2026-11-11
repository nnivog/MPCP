"""0004: version history and effective-dated assignments (plan 1.4, checkpoint 1b).

* mp_versions / cp_versions: full row snapshot per change, seeded with one row
  per current item.
* cp_assignments / mp_assignments (emp_id, responsibility, is_primary,
  valid_from, valid_to). Seeded from cp_owners U emp_cps and mp_owners U emp_mps
  as responsibility 'owner', is_primary 0 until the owner names a primary (OD8).
  No reviewer or approver rows are seeded. The legacy owner tables are kept in
  sync one way (assignments win) so the existing UI keeps working.
* employees.transferred_to / transferred_at for the transfer marker (1.5).
"""
import datetime
import json

from database.migrations import add_columns

ID = 4
NAME = 'history'


def department(conn, ctx):
    now = datetime.datetime.now().isoformat(timespec='seconds')
    today = datetime.date.today().isoformat()
    for kind in ('mp', 'cp'):
        conn.execute(f"""CREATE TABLE IF NOT EXISTS {kind}_versions(
            id INTEGER PRIMARY KEY AUTOINCREMENT, {kind}_id TEXT NOT NULL, version INTEGER NOT NULL,
            snapshot TEXT NOT NULL, changed_by TEXT, changed_at TEXT, reason TEXT DEFAULT '',
            UNIQUE({kind}_id, version))""")
        conn.execute(f"""CREATE TABLE IF NOT EXISTS {kind}_assignments(
            id INTEGER PRIMARY KEY AUTOINCREMENT, {kind}_id TEXT NOT NULL, emp_id TEXT NOT NULL,
            responsibility TEXT NOT NULL DEFAULT 'owner', is_primary INTEGER DEFAULT 0,
            valid_from TEXT NOT NULL, valid_to TEXT, created_at TEXT, closed_reason TEXT DEFAULT '')""")
        conn.execute(f'CREATE INDEX IF NOT EXISTS idx_{kind}_asg_item ON {kind}_assignments({kind}_id, emp_id)')
        table = f'{kind}s'
        for r in conn.execute(f'SELECT * FROM {table}').fetchall():
            snap = json.dumps(dict(r), default=str)
            conn.execute(f'INSERT OR IGNORE INTO {kind}_versions({kind}_id,version,snapshot,changed_by,changed_at,reason) '
                         'VALUES(?,?,?,?,?,?)', (r['id'], 1, snap, 'migration', now, 'baseline'))
        owners = conn.execute(
            f'SELECT {kind}_id AS item, emp_id FROM {kind}_owners UNION '
            f'SELECT {kind}_id AS item, emp_id FROM emp_{kind}s').fetchall()
        for o in owners:
            if not o['item'] or not o['emp_id']:
                continue
            conn.execute(f'INSERT INTO {kind}_assignments({kind}_id,emp_id,responsibility,is_primary,valid_from,created_at) '
                         'VALUES(?,?,?,?,?,?)', (o['item'], o['emp_id'], 'owner', 0, '1900-01-01', now))
    add_columns(conn, 'employees', [('transferred_to', 'TEXT'), ('transferred_at', 'TEXT')])
