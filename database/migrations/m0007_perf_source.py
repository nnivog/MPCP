"""0007: derived results (MPCP_DATA_MANAGEMENT_PLAN.md C.1, C.7, C.10 E8, E19).

* perf.source: 'manual' | 'import' | 'dataset:<code>'. Existing rows keep NULL
  (legacy); no existing value is rewritten.
* ds_conflicts: a derived key that collides with a manual result
  (state open | keep_manual | replaced | released).
* ds_held: derived keys in reviewed months whose new values were not ticked
  (OD-DM14) or that are kept manual; their perf row is not re-derived.
Additive only.
"""
from database.migrations import add_columns, run_all

ID = 7
NAME = 'perf_source'

STATEMENTS = [
    """CREATE TABLE IF NOT EXISTS ds_conflicts(
        id TEXT PRIMARY KEY, cp_id TEXT NOT NULL, emp_id TEXT NOT NULL, period_key TEXT NOT NULL,
        dataset_id TEXT, perf_id TEXT, state TEXT NOT NULL,
        created_batch TEXT, created_at TEXT, resolved_by TEXT, resolved_at TEXT, reason TEXT,
        UNIQUE(cp_id, emp_id, period_key))""",
    """CREATE TABLE IF NOT EXISTS ds_held(
        dataset_id TEXT NOT NULL, emp_id TEXT NOT NULL, cp_id TEXT NOT NULL, period_key TEXT NOT NULL,
        since_batch TEXT, reason TEXT, PRIMARY KEY(dataset_id, emp_id, cp_id, period_key))""",
]


def department(conn, ctx):
    add_columns(conn, 'perf', [('source', 'TEXT')])
    run_all(conn, STATEMENTS)
