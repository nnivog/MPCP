"""0006: performance datasets (MPCP_DATA_MANAGEMENT_PLAN.md C.0-C.5, E, C.10 E19).

* perf_datasets: versioned definitions; one current version per code.
* ds_records: one row per record key (Company + Doc_No (+ Doc_Line) + CP_Ref),
  only the C.0 and kept columns; soft deactivation only.
* ds_record_history: before-image of every update.
* ds_cp_links: one active dataset per CP (enforces cp_already_linked).
* import_decisions: ticks and reasons per (batch, record key, decision kind); also in
  master.db for departments / lookups batches.
Additive only: no existing row is changed.
"""
from database.migrations import run_all

ID = 6
NAME = 'datasets'

STATEMENTS = [
    """CREATE TABLE IF NOT EXISTS perf_datasets(
        id TEXT NOT NULL, version INTEGER NOT NULL, code TEXT NOT NULL, name TEXT NOT NULL,
        kind TEXT NOT NULL DEFAULT 'event', definition_json TEXT NOT NULL,
        active INTEGER DEFAULT 1, is_current INTEGER DEFAULT 0, change_counter INTEGER DEFAULT 0,
        created_by TEXT, created_at TEXT, PRIMARY KEY(id, version))""",
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_perf_datasets_code ON perf_datasets(code, version)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_perf_datasets_current ON perf_datasets(code) WHERE is_current = 1',
    """CREATE TABLE IF NOT EXISTS ds_records(
        id INTEGER PRIMARY KEY AUTOINCREMENT, dataset_id TEXT NOT NULL, record_key TEXT NOT NULL,
        row_hash TEXT NOT NULL, data_json TEXT NOT NULL, company TEXT, event_date TEXT,
        period_key TEXT, fy TEXT, location_code TEXT, sector_code TEXT,
        cp_id TEXT NOT NULL, emp_id TEXT NOT NULL, status TEXT NOT NULL, raw_status TEXT,
        first_batch TEXT, last_batch TEXT, missing_since TEXT,
        deactivated_at TEXT, deactivated_by TEXT, deactivated_reason TEXT,
        UNIQUE(dataset_id, record_key))""",
    'CREATE INDEX IF NOT EXISTS ix_ds_records_period ON ds_records(dataset_id, period_key)',
    'CREATE INDEX IF NOT EXISTS ix_ds_records_cp ON ds_records(cp_id, period_key, emp_id)',
    'CREATE INDEX IF NOT EXISTS ix_ds_records_event ON ds_records(dataset_id, event_date)',
    """CREATE TABLE IF NOT EXISTS ds_record_history(
        id INTEGER PRIMARY KEY AUTOINCREMENT, record_id INTEGER NOT NULL, batch_id TEXT NOT NULL,
        old_hash TEXT, old_data_json TEXT, changed_at TEXT)""",
    'CREATE INDEX IF NOT EXISTS ix_ds_record_history ON ds_record_history(record_id, batch_id)',
    'CREATE TABLE IF NOT EXISTS ds_cp_links(cp_id TEXT PRIMARY KEY, dataset_id TEXT NOT NULL)',
    """CREATE TABLE IF NOT EXISTS import_decisions(
        batch_id TEXT NOT NULL, record_key TEXT NOT NULL, kind TEXT NOT NULL,
        value_json TEXT, reason TEXT, decided_by TEXT, decided_at TEXT, basis_hash TEXT,
        PRIMARY KEY(batch_id, record_key, kind))""",
]


def department(conn, ctx):
    run_all(conn, STATEMENTS)


def master(conn, ctx):
    """Decisions on departments / lookups batches, which live in master.db."""
    run_all(conn, [STATEMENTS[-1]])
