"""0010: the result lifecycle (MPCP_WORKFLOW_POLICY.md 3.1).

Phase 3 adds a second axis to a result. They must not be confused:

  * `perf.status`  — the **verdict**: C, NC, NA, PENDING_POLICY. The scoring
    service decides it from the CP's rule.
  * `perf.wf_state` — the **lifecycle**: draft, submitted, under_review,
    approved, rejected. A person decides it, following the policy.

A result can be compliant and unapproved, or approved and non-compliant. Storing
both in one column would recreate the ambiguity `perf.status_override` had to be
added to undo.

Existing rows become `submitted` (OD-W7 as drafted): under OD-W2 (b) only a
non-compliant result is ever approved, so marking a year of history `approved`
would claim a review that never happened. `submitted` is exactly true — the work
was filed and counted, and nobody has signed off the failures yet.

Additive only: no existing column or row is rewritten.
"""
from database.migrations import add_columns

ID = 10
NAME = 'workflow'


def department(conn, ctx):
    add_columns(conn, 'perf', [
        ('wf_state', "TEXT"),
        ('wf_actor', 'TEXT'),        # username who made the last transition
        ('wf_at', 'TEXT'),           # when, ISO
        ('wf_reason', 'TEXT'),       # required on reject and amend
    ])
    # every result that already exists was filed and counted, and reviewed by nobody
    conn.execute("UPDATE perf SET wf_state='submitted' WHERE wf_state IS NULL")
