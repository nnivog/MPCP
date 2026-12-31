"""0013: indexes the audit log is read by, not only written to.

The trail has had an index on `ts` since 0003, which is what an append-only
writer needs. Phase 3 made it something people *read*: under OD-W3 (b) an
approval moves no figure, so the record that a named person looked at a failure
is the deliverable, and a screen that can filter it has to look rows up by
action and by what they are about.

Without these, every filtered page is a full scan of a table that only grows.
Indexes only: no column, no row and no value changes.
"""
ID = 13
NAME = 'audit_index'


def master(conn, ctx):
    conn.execute('CREATE INDEX IF NOT EXISTS idx_audit_log_action ON audit_log(action)')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_audit_log_target ON audit_log(target_type, target_id)')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_audit_log_dept ON audit_log(dept_code)')
