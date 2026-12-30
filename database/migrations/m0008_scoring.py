"""0008: structured CP definition and stored scores (MPCP_SCORING_POLICY.md 3.1, 3.5).

Closes the data half of D11: `cps.target` is free text and was re-parsed on every
write with a digit-extraction that corrupts ranges and compound targets. It is
parsed **once**, here, with a strict parser that refuses anything ambiguous, and
is then never read again. The original text is kept verbatim for reference.

Nothing is guessed silently:
  * tolerance_pct is left NULL for every CP and reported `tolerance_unset`
    (OD-S1 c: no default, no fallback; an unset CP scores PENDING_POLICY).
  * direction is seeded from the old unit heuristic and every CP is reported
    `direction_seeded` for the owner's OD-S6 review.
  * a target the strict parser cannot read leaves target_val NULL and is
    reported `target_unparsed`; that CP also scores PENDING_POLICY.
Additive only: no existing column or row is rewritten.
"""
import datetime
import re

from database.migrations import add_columns

ID = 8
NAME = 'scoring'

# unit -> metric_type, and the lower-is-better set the old calc_status sniffed for
_DURATION = ('day', 'hour', 'hr')
_UNIT_TYPE = {'%': 'percentage', 'days': 'duration', 'day': 'duration', 'hours': 'duration',
              'hour': 'duration', 'hrs': 'duration', 'hr': 'duration', 'count': 'count',
              'nos': 'count', 'no': 'count', 'trips': 'count', 'tons': 'count', 'ton': 'count'}

# one number, then an optional unit word: "95%", "15 Days", "3", "100 %".
_STRICT = re.compile(r'^\s*([0-9]+(?:\.[0-9]+)?)\s*([%A-Za-z]*)\s*$')
# anything naming a second number or a span is a range/compound target: refuse it
_AMBIGUOUS = re.compile(r'[0-9]\s*(?:-|–|—|/|\\|,|to\b|and\b|&|\+|<|>|≤|≥)|'
                        r'(?:-|–|—|/|\\|,|to\b|and\b|&|\+|<|>|≤|≥)\s*[0-9]', re.I)


def parse_target(raw):
    """(value, unit, reason). value is None when the text is not a single clean target.

    The old parser kept every digit and dot, so "5-10 Days" became 510 and
    "95% / 3 Days" became 953. Anything that is not one number plus one optional
    unit is refused here and reported instead.
    """
    text = (raw or '').strip()
    if not text:
        return None, None, 'target_empty'
    if _AMBIGUOUS.search(text):
        return None, None, 'target_range_or_compound'
    m = _STRICT.match(text)
    if not m:
        return None, None, 'target_unreadable'
    unit = (m.group(2) or '').strip()
    # a bare number carries no unit, and the unit decides the direction: report it
    return float(m.group(1)), unit or None, None if unit else 'unit_missing'


def classify(unit):
    u = (unit or '').strip().lower()
    metric = _UNIT_TYPE.get(u) or ('duration' if any(d in u for d in _DURATION) else 'count')
    direction = 'lower_better' if any(d in u for d in _DURATION) else 'higher_better'
    return metric, direction


def department(conn, ctx):
    now = datetime.datetime.now().isoformat(timespec='seconds')
    add_columns(conn, 'cps', [
        ('metric_type', 'TEXT'), ('direction', 'TEXT'), ('target_val', 'REAL'),
        ('min_val', 'REAL'), ('max_val', 'REAL'), ('unit', 'TEXT'),
        ('tolerance_pct', 'REAL'), ('weight', 'REAL'),
    ])
    # 3.5: the honest figure and the figure that aggregates are both stored
    add_columns(conn, 'perf', [('achievement_pct', 'REAL'), ('score_pct', 'REAL')])
    conn.execute("""CREATE TABLE IF NOT EXISTS migration_report(
        id INTEGER PRIMARY KEY AUTOINCREMENT, migration INTEGER, table_name TEXT, row_id TEXT,
        issue TEXT, detail TEXT, created_at TEXT)""")

    def report(row_id, issue, detail):
        conn.execute('INSERT INTO migration_report(migration,table_name,row_id,issue,detail,created_at) '
                     'VALUES(?,?,?,?,?,?)', (ID, 'cps', row_id, issue, detail, now))

    for cp_id, ref, raw in conn.execute(
            'SELECT id, ref, target FROM cps WHERE direction IS NULL').fetchall():
        val, unit, reason = parse_target(raw)
        metric, direction = classify(unit)
        conn.execute('UPDATE cps SET metric_type=?, direction=?, target_val=?, unit=? WHERE id=?',
                     (metric, direction, val, unit, cp_id))
        if reason == 'unit_missing':
            report(cp_id, 'unit_missing', f'{ref}: target {val:g} has no unit — set one (OD-S6)')
        elif reason:
            report(cp_id, 'target_unparsed', f'{ref}: {reason}: {raw!r}')
        report(cp_id, 'direction_seeded', f'{ref}: {direction} from unit {unit!r} — confirm (OD-S6)')
        # OD-S1 (c): no default tolerance exists, so every CP starts unset
        report(cp_id, 'tolerance_unset', f'{ref}: set a tolerance before this CP can be scored')
