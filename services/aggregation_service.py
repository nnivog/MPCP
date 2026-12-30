"""Scored performance rows and the roll-up every report reads (Phase 2b).

`scoring_service` decides what one result is worth. This module decides which rows
a report is about, which rows should exist and do not, and how the figures combine
on the way up. Together they are the only source of a number in MPCP: the two
roll-up families this replaces in `app.py` — volume `SUM(compliant)/SUM(total)` and
status share `COUNT(status='C')/COUNT(*)` — disagreed with each other, so the same
employee showed two different figures on two screens (D10).

The hierarchy of policy 3.7 (OD-S4 a), stated once:

* A **cell** is one (employee, MP, period). Inside it the CPs carry weights that
  must total 100, so a cell's figure is the CP-weighted mean.
* An MP, employee, month, FY or department figure is the **equal mean of its
  cells**. Cells are not weighted against each other: an employee with two MPs
  does not count twice for having been given more work.
* A **single CP's** figure needs no weighting at all — one CP carries one weight —
  so it is the equal mean of that CP's own rows.

Record volume never enters any of it: a CP with 10,000 records cannot decide a
department's figure, which is why the volume formula was rejected at the gate.
"""
import collections

from services import calendar_service as cal
from services import scoring_service as sc
from services import workflow_service as wf

Cell = collections.namedtuple('Cell', 'emp_id mp_id period_key')


#: the two tables `load` may read. The staff TEMP VIEW (OD6) shadows `perf` with
#: that person's own rows, which is right for every report and wrong for exactly
#: one caller: a team lead cannot review failures they are not allowed to see
#: (OD-W1 a). That caller reads `main.perf` and passes the employee ids it is
#: entitled to; nothing else may name it.
_TABLES = ('perf', 'main.perf')


def load(db, fys=None, emp_ids=None, cp_ids=None, ids=None, wf_states=None, table='perf'):
    """Performance rows with the CP definition that scores them.

    A row whose CP was deleted still has history worth reporting, so the join is
    outer: the row comes back with no definition and scores PENDING_POLICY rather
    than vanishing from the figures.

    The lifecycle columns travel with the row because the review queue scores and
    lists in one pass: which results are waiting is derived from the current
    verdict (workflow policy 3.3), so the two cannot be fetched separately.
    """
    if table not in _TABLES:
        raise ValueError(f'load() may not read {table!r}')
    wh, params = ['1=1'], []
    if fys:
        wh.append('p.fy IN (%s)' % ','.join('?' * len(fys)))
        params += list(fys)
    if emp_ids:
        wh.append('p.emp_id IN (%s)' % ','.join('?' * len(emp_ids)))
        params += list(emp_ids)
    if cp_ids:
        wh.append('p.cp_id IN (%s)' % ','.join('?' * len(cp_ids)))
        params += list(cp_ids)
    if ids:
        wh.append('p.id IN (%s)' % ','.join('?' * len(ids)))
        params += list(ids)
    if wf_states:
        # a row filed before the lifecycle existed reads as the default state, the
        # same way workflow_service reads it, or it would be in no queue at all
        wh.append("COALESCE(NULLIF(p.wf_state, ''), ?) IN (%s)"
                  % ','.join('?' * len(wf_states)))
        params += [wf.DEFAULT_STATE] + list(wf_states)
    return db.execute(
        'SELECT p.id, p.fy, p.bs_month, p.quarter, p.period_key, p.emp_id, p.emp_code, '
        '       p.mp_id, p.mp_ref, p.cp_id, p.cp_ref, p.metric, p.actual_val, p.unit, '
        '       p.total, p.compliant, p.source, p.status AS stored_status, '
        '       p.status_override, p.notes, p.entry_date, '
        '       p.wf_state, p.wf_actor, p.wf_at, p.wf_reason, '
        '       c.direction, c.target_val, c.min_val, c.max_val, c.tolerance_pct, c.weight, '
        '       c.freq, c.title AS cp_title '
        f'FROM {table} p LEFT JOIN cps c ON c.id = p.cp_id '
        'WHERE ' + ' AND '.join(wh) +
        ' ORDER BY p.period_key, p.emp_code, p.mp_ref, p.cp_ref', params).fetchall()


def score(rows):
    """Attach the policy's figures to each row. The stored status is left alone."""
    out = []
    for r in rows:
        d = dict(r)
        cp = {k: d.get(k) for k in sc.CP_FIELDS}
        d.update(sc.score_row(d.get('actual_val'), cp))
        out.append(d)
    return out


# ── what should have been submitted (policy 3.3, OD-S2 a) ───────────────────

#: how many results an FY expects, by CP frequency. Every frequency rolls up to
#: the BS month (Phase 1 period_key), so anything monthly or finer expects each
#: month; a quarterly CP expects one result per quarter, in any month of it.
_PER_QUARTER = ('quarterly', 'quarter')
_PER_YEAR = ('annual', 'annually', 'yearly', 'year')


def expected_periods(fy, freq):
    """The period keys an FY expects for one CP.

    Returns a list of (bucket, [period_key, ...]): a bucket is satisfied by a
    result in any of its period keys, which is what makes a quarterly CP expect
    four results rather than twelve.
    """
    months = [cal.period_key(fy, m) for m in cal.BS_MONTHS]
    f = (freq or '').strip().lower()
    if f in _PER_YEAR:
        return [(f'{fy}/Y', months)]
    if f in _PER_QUARTER:
        return [(f'{fy}/Q{i + 1}', months[i * 3:i * 3 + 3]) for i in range(4)]
    return [(k, [k]) for k in months]


def assignments(db, fys, emp_ids=None, cp_ids=None):
    """What each owner owes per FY, with the fields a report groups by.

    An assignment is owed for a month when its window overlaps that month, so a
    CP assigned halfway through the year is not counted as missing before it was
    anyone's job.
    """
    owed = collections.defaultdict(list)
    wh = ["a.responsibility = 'owner'", 'c.deleted_at IS NULL',
          '(a.valid_to IS NULL OR a.valid_to >= ?)']
    params = [min(f'{str(f).split("-")[0]}-01-01' for f in fys) if fys else '0000-01-01']
    # the expectation must cover exactly what the caller asked about, or one
    # employee's report counts another's missing months as their own
    if emp_ids:
        wh.append('a.emp_id IN (%s)' % ','.join('?' * len(emp_ids)))
        params += list(emp_ids)
    if cp_ids:
        wh.append('a.cp_id IN (%s)' % ','.join('?' * len(cp_ids)))
        params += list(cp_ids)
    rows = db.execute(
        "SELECT a.emp_id, a.cp_id, a.valid_from, a.valid_to, c.freq, c.mp_id, c.weight, "
        "       c.ref AS cp_ref, e.emp_code, m.ref AS mp_ref "
        "FROM cp_assignments a "
        "JOIN cps c ON c.id = a.cp_id "
        "LEFT JOIN employees e ON e.id = a.emp_id "
        "LEFT JOIN mps m ON m.id = c.mp_id "
        "WHERE " + ' AND '.join(wh), params).fetchall()
    for fy in fys:
        bounds = {m: (lo, hi) for m, lo, hi in cal.month_bounds(fy)}
        for r in rows:
            ident = (r['emp_id'], r['cp_id'], r['mp_id'], r['freq'],
                     r['emp_code'], r['cp_ref'], r['mp_ref'], r['weight'])
            for month in cal.BS_MONTHS:
                lo, hi = bounds[month]
                if (r['valid_from'] or '') <= hi and (r['valid_to'] or '9999-12-31') >= lo:
                    owed[ident].append(cal.period_key(fy, month))
    return owed


def _month_of(period_key):
    return cal.BS_MONTHS[int(period_key.split('/M')[1]) - 1]


def with_missing(db, scored, fys, emp_ids=None, cp_ids=None):
    """`scored` plus a MISSING entry for every expected result that is not there.

    This is the whole point of OD-S2 (a): before it, a month with no row simply
    did not appear, so submitting nothing scored 100 % (D1). A missing entry
    carries the same grouping fields a real row has, so it cannot slip out of a
    report by being grouped under None, and it carries its CP's weight, so a month
    where only some CPs were submitted is not mistaken for a half-weighted MP.
    """
    have = {(r['emp_id'], r['cp_id'], r['period_key']) for r in scored}
    rows = list(scored)
    for ident, owed_keys in assignments(db, fys, emp_ids, cp_ids).items():
        emp_id, cp_id, mp_id, freq, emp_code, cp_ref, mp_ref, weight = ident
        owed = set(owed_keys)
        for fy in fys:
            for _bucket, keys in expected_periods(fy, freq):
                in_fy = [k for k in keys if k in owed]
                if not in_fy or any((emp_id, cp_id, k) in have for k in in_fy):
                    continue
                pkey = in_fy[0]
                rows.append({
                    'emp_id': emp_id, 'cp_id': cp_id, 'mp_id': mp_id, 'period_key': pkey,
                    'fy': fy, 'bs_month': _month_of(pkey), 'quarter': cal.QUARTER[_month_of(pkey)],
                    'emp_code': emp_code, 'cp_ref': cp_ref, 'mp_ref': mp_ref,
                    'status': sc.MISSING, 'score_pct': None, 'achievement_pct': None,
                    'weight': weight, 'actual_val': None, 'reason': 'not_submitted'})
    return rows


def schedule(db, fys, rows, emp_ids=None, cp_ids=None):
    """Every expected bucket, with the result that satisfies it if there is one.

    `with_missing` answers *was it filed?* This answers *which window was it due
    in?*, which is a different question only because a quarterly CP is owed once
    for three months (policy 3.3): a deadline attaches to the **bucket**, not to
    each month in it (workflow policy 3.6, OD-W5 a). The anchor is the bucket's
    **last** owed month, because nothing can be late before its period is over.

    No date arithmetic happens here. What a bucket owes is an expectation, and
    when it is due is a calendar question the caller asks `calendar_service`.
    """
    have = {}
    for r in rows:
        have.setdefault((r.get('emp_id'), r.get('cp_id')), {})[r.get('period_key')] = r
    out = []
    for ident, owed_keys in assignments(db, fys, emp_ids, cp_ids).items():
        emp_id, cp_id, mp_id, freq, emp_code, cp_ref, mp_ref, _weight = ident
        owed, mine = set(owed_keys), have.get((emp_id, cp_id), {})
        for fy in fys:
            for bucket, keys in expected_periods(fy, freq):
                in_fy = [k for k in keys if k in owed]
                if not in_fy:
                    continue
                out.append({
                    'emp_id': emp_id, 'emp_code': emp_code, 'cp_id': cp_id, 'cp_ref': cp_ref,
                    'mp_id': mp_id, 'mp_ref': mp_ref, 'fy': fy, 'freq': freq, 'bucket': bucket,
                    'period_key': in_fy[-1], 'bs_month': _month_of(in_fy[-1]),
                    'result': next((mine[k] for k in in_fy if k in mine), None)})
    return out


# ── roll-up (policy 3.7) ────────────────────────────────────────────────────

def _cell_of(row):
    return Cell(row.get('emp_id'), row.get('mp_id'), row.get('period_key'))


def _weights(rows):
    """CP weights inside one cell, equal when none is set (policy 3.4)."""
    cps = [{'id': r.get('cp_id'), 'weight': r.get('weight')} for r in rows]
    seen, uniq = set(), []
    for c in cps:
        if c['id'] not in seen:
            seen.add(c['id'])
            uniq.append(c)
    try:
        return sc.resolve_weights(uniq)
    except sc.PolicyError:
        # a half-weighted MP cannot be scored by guessing the rest; report it as
        # pending rather than inventing a split (3.4 rejects auto-normalising)
        return None


def rolled(rows, at_cp=False):
    """One figure for an arbitrary set of rows (policy 3.7).

    `at_cp` when the set is one CP's rows, where weighting is a no-op and each row
    counts equally; otherwise the rows are grouped into cells first.
    """
    return _rolled_rows(rows) if at_cp else _rolled_cells(rows)


def aggregate(rows, keys):
    """{key tuple: scoring_service.Rolled} for the requested grouping.

    `keys` are row fields, e.g. ('fy',), ('fy', 'mp_ref'), ('emp_code',). Naming
    a CP field ('cp_ref' or 'cp_id') groups at CP level, where weighting is a
    no-op and every row counts equally; anything else groups by cell.
    """
    at_cp = any(k in ('cp_ref', 'cp_id') for k in keys)
    groups = collections.defaultdict(list)
    for r in rows:
        groups[tuple(r.get(k) for k in keys)].append(r)
    return {k: rolled(v, at_cp) for k, v in groups.items()}


def _rolled_rows(rows):
    """One CP: the equal mean of its own rows (one CP carries one weight)."""
    return sc.roll_up([dict(r, weight=1.0) for r in rows])


def _rolled_cells(rows):
    """Cells weighted inside, equal between (policy 3.7).

    The score is the equal mean of the cells, but the counters are results: a
    cell holding three scored CPs is one vote on the figure and three submitted
    results on the submission rate. Counting cells there instead would have the
    screen report "1 of 3 submitted" for a month that was filed in full.
    """
    cells = collections.defaultdict(list)
    for r in rows:
        cells[_cell_of(r)].append(r)
    items = []
    scored = missing = pending = compliant = non_compliant = 0
    for cell_rows in cells.values():
        w = _weights(cell_rows)
        if w is None:
            # a half-weighted MP is not scored by guessing the rest (3.4 rejects
            # auto-normalising); the whole cell waits for the weights
            pending += len(cell_rows)
            continue
        inner = sc.roll_up([dict(r, weight=w.get(r.get('cp_id'), 0.0)) for r in cell_rows])
        scored += inner.scored
        missing += inner.missing
        pending += inner.pending
        compliant += inner.compliant
        non_compliant += inner.non_compliant
        if inner.score_pct is not None:
            # the cell's own figure, carrying no outcome of its own: C and NC are
            # properties of a result, and the counts above already hold them
            items.append({'score_pct': inner.score_pct, 'weight': 1.0})
    total = scored + missing + pending
    return sc.roll_up(items)._replace(
        scored=scored, missing=missing, pending=pending, expected=total,
        compliant=compliant, non_compliant=non_compliant,
        submission_pct=round((scored + pending) / total * 100.0, 2) if total else None)
