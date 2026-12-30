"""0009: record that a status was set by a person, not computed (OD-S8).

`_upsert_perf` stores `override or computed` in `perf.status`, so a dept_admin's
deliberate C/NC/NA correction and a status left over from the pre-policy formula
look identical in the row. `tools/rescore.py` therefore cannot tell them apart
and would overwrite both.

`perf.status_override` holds the value a person chose, or NULL when the status
was computed. From here on the rescore keeps an overridden row and rewrites only
the computed ones.

Rows written **before** this migration carry NULL, which means "not known to be
an override" rather than "not an override": nothing in the audit log distinguishes
a replace that set a status from one that did not, so the history cannot be
recovered. The rescore still reports those rows for the owner to read.

Additive only: no existing column or row is rewritten.
"""
from database.migrations import add_columns

ID = 9
NAME = 'status_override'


def department(conn, ctx):
    add_columns(conn, 'perf', [('status_override', 'TEXT')])
