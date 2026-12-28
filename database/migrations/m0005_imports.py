"""0005: import batch history (MPCP_DATA_MANAGEMENT_PLAN.md E, C.9, C.10 E3/E6).

* import_batches / import_batch_rows in every department DB (dataset and
  department-master batches) and in master.db (departments / lookups batches).
* Unique, case-insensitive codes for sectors and roles, after a duplicate
  precheck (none in the live data on 2026-11-14). A duplicate aborts this DB's
  migration with a report, as m0003 does.
Additive only: no existing row is changed.
"""
from database.migrations import has_table, run_all

ID = 5
NAME = 'imports'

BATCH_TABLES = [
    """CREATE TABLE IF NOT EXISTS import_batches(
        id TEXT PRIMARY KEY, kind TEXT NOT NULL,
        dataset_id TEXT, dataset_version INTEGER, source_id TEXT,
        file_name TEXT, file_sha256 TEXT, file_size INTEGER, stored_path TEXT,
        mode TEXT NOT NULL, coverage_from TEXT, coverage_to TEXT,
        status TEXT NOT NULL,
        counts_json TEXT, error TEXT, backup_id TEXT,
        created_by TEXT, created_at TEXT, committed_by TEXT, committed_at TEXT,
        expires_at TEXT,
        committing_pid INTEGER, committing_host TEXT, committing_started_at TEXT,
        basis_json TEXT, outcome_digest TEXT, result_json TEXT,
        undone_by TEXT, undone_at TEXT, undo_reason TEXT)""",
    'CREATE INDEX IF NOT EXISTS ix_import_batches_status ON import_batches(status)',
    'CREATE INDEX IF NOT EXISTS ix_import_batches_kind ON import_batches(kind, created_at)',
    """CREATE TABLE IF NOT EXISTS import_batch_rows(
        id INTEGER PRIMARY KEY AUTOINCREMENT, batch_id TEXT NOT NULL,
        row_no INTEGER, entity TEXT NOT NULL, record_key TEXT,
        outcome TEXT NOT NULL, reason TEXT, before_json TEXT, after_json TEXT)""",
    'CREATE INDEX IF NOT EXISTS ix_import_batch_rows ON import_batch_rows(batch_id, row_no)',
    'CREATE INDEX IF NOT EXISTS ix_import_batch_rows_key ON import_batch_rows(record_key)',
]


def _ci_duplicates(conn, table):
    if not has_table(conn, table):
        return []
    return [{'table': table, 'column': 'code', 'value': r['v'], 'count': r['n'], 'ids': r['ids']}
            for r in conn.execute(f"""SELECT LOWER(TRIM(code)) v, COUNT(*) n, GROUP_CONCAT(id) ids FROM {table}
                                      WHERE code IS NOT NULL AND code<>'' GROUP BY 1 HAVING n>1""")]


def precheck_department(conn):
    return _ci_duplicates(conn, 'sectors') + _ci_duplicates(conn, 'roles')


def department(conn, ctx):
    run_all(conn, BATCH_TABLES)
    if has_table(conn, 'sectors'):
        conn.execute('CREATE UNIQUE INDEX IF NOT EXISTS ux_sectors_code ON sectors(code COLLATE NOCASE)')
    if has_table(conn, 'roles'):
        conn.execute('CREATE UNIQUE INDEX IF NOT EXISTS ux_roles_code ON roles(code COLLATE NOCASE)')


def master(conn, ctx):
    run_all(conn, BATCH_TABLES)
