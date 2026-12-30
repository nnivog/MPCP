"""0011: the submission window (MPCP_WORKFLOW_POLICY.md 3.6, OD-W5 a).

`aggregation_service.expected_periods` has always known *what* a CP owes per
year. It has never known *when*, so nothing could be called late and no reminder
could be sent. The owner chose a department-wide window: a result is due
`submit_days` after its period ends, and its review `review_days` after that.

Two numbers, one row, typed. A key/value settings table would take any new
setting without a migration, which is exactly what ground rule 3 asks us not to
have: a schema change should be a numbered migration someone can read.

The defaults are the ones the owner approved. An existing department gets them
and is no worse off than before, because nothing was late before either.
"""
ID = 11
NAME = 'submission_window'

TABLE = """CREATE TABLE IF NOT EXISTS dept_settings(
  id INTEGER PRIMARY KEY CHECK(id = 1),
  submit_days INTEGER NOT NULL DEFAULT 10,
  review_days INTEGER NOT NULL DEFAULT 10,
  updated_at TEXT DEFAULT '', updated_by TEXT DEFAULT '')"""


def department(conn, ctx):
    conn.execute(TABLE)
    conn.execute('INSERT OR IGNORE INTO dept_settings(id, submit_days, review_days) '
                 'VALUES(1, 10, 10)')
