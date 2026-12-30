"""0012: evidence on a result (MPCP_WORKFLOW_POLICY.md 3.7, OD-W6 a).

Optional on any result and required on none. A reviewer who wants evidence
sends the result back asking for it, which is the lever that already exists, so
nothing here blocks a write.

The **file** never goes in the database: the row records what was uploaded,
where it is on disk and what it hashed to, and `database/backup.py` archives the
tree beside the databases. A soft delete keeps the row, because "a file was
attached and then removed" is part of the record even when the bytes are gone.
"""
ID = 12
NAME = 'evidence'

TABLE = """CREATE TABLE IF NOT EXISTS evidence(
  id TEXT PRIMARY KEY,
  perf_id TEXT NOT NULL,
  filename TEXT NOT NULL,            -- what the person called it
  stored TEXT NOT NULL,              -- what it is called on disk: never their name
  size INTEGER NOT NULL DEFAULT 0,
  sha256 TEXT NOT NULL DEFAULT '',
  content_type TEXT DEFAULT '',
  uploaded_by TEXT DEFAULT '',
  uploaded_at TEXT DEFAULT '',
  deleted_at TEXT, deleted_by TEXT DEFAULT '')"""


def department(conn, ctx):
    conn.execute(TABLE)
    conn.execute('CREATE INDEX IF NOT EXISTS ix_evidence_perf ON evidence(perf_id)')
