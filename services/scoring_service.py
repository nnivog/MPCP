"""The one scoring engine (MPCP_SCORING_POLICY.md, approved 2026-12-28).

Every figure MPCP shows must come from here. No other module may compute a status,
an achievement, a percentage or a roll-up; a second formula anywhere is a defect
(policy 3.7).

Checkpoint 2a builds the engine only: nothing reads it yet. It is wired in, and the
formulas it supersedes are deleted, in the checkpoints that follow —
`submission_service.calc_status` and `parse_target` (D1, D11) in 2c, both roll-up
families in `app.py` and the inline RAG copies in `index.html` (D10, D20) in 2b.
See PHASE_2_IMPLEMENTATION_PLAN.md.

Policy decisions this implements, and the rules that follow from them:

3.2 / OD-S1 (c)  Tolerance is per CP with **no default and no fallback**. A CP
                 whose `tolerance_pct` is NULL yields PENDING_POLICY and no score.
                 It is never scored at 0 and never at 5 %. A tolerance of 0 is a
                 valid explicit choice and is not the same as unset.
3.3 / OD-S2 (a)  A month with no result is not scored at all; it is counted as a
                 missed submission in a second figure reported beside the first.
3.4 / OD-S3 (a)  Weights are per CP, equal when unset, and must sum to 100 within
                 an (employee, MP, FY). A wrong sum is an error, never normalised.
3.5              Achievement is recorded uncapped and capped at 100 % for roll-up.
3.7 / OD-S4 (a)  Every level is the weighted mean of the level below.
"""
import collections

# policy 3.6: the bands, in one place, replacing the inline copies in index.html
GREEN, AMBER = 95.0, 80.0

C, NC = 'C', 'NC'
PENDING_POLICY = 'PENDING_POLICY'   # the data is present; the CP's rule is not
MISSING = 'MISSING'                 # expected, never submitted (policy 3.3)


#: the CP columns score_row reads. Every caller builds its mapping from these,
#: so adding a field to the policy does not leave one caller behind.
CP_FIELDS = ('direction', 'target_val', 'min_val', 'max_val', 'tolerance_pct', 'weight')


class PolicyError(ValueError):
    """A CP definition that the policy cannot score. Reported, never guessed around."""


def rag(score_pct):
    """policy 3.6. `None` means 'no expected submission' and is the only grey."""
    if score_pct is None:
        return 'grey'
    if score_pct >= GREEN:
        return 'green'
    if score_pct >= AMBER:
        return 'amber'
    return 'red'          # D20: 0 % is red, not grey — the figure exists


def _threshold(target, direction, tol):
    """The actual value at which the CP is still compliant."""
    slack = target * tol / 100.0
    return target + slack if direction == 'lower_better' else target - slack


def score_row(actual, cp):
    """Score one (employee, CP, month) result.

    `cp` is a mapping with direction, target_val, min_val, max_val, tolerance_pct.
    Returns {status, achievement_pct, score_pct, threshold, reason}: achievement_pct
    is the uncapped honest figure (policy 3.5), score_pct the capped one that
    aggregates, and both are None when the row cannot be scored.
    """
    unscored = {'status': PENDING_POLICY, 'achievement_pct': None, 'score_pct': None,
                'threshold': None}
    tol = cp.get('tolerance_pct')
    if tol is None:
        return dict(unscored, reason='tolerance_unset')
    if tol < 0:
        raise PolicyError('tolerance_pct cannot be negative')
    direction = cp.get('direction')
    if direction not in ('higher_better', 'lower_better', 'range'):
        return dict(unscored, reason='direction_unset')
    if actual is None:
        return dict(unscored, reason='no_actual')     # D1: never a silent C, never a silent 0
    try:
        actual = float(actual)
    except (TypeError, ValueError):
        return dict(unscored, reason='actual_not_numeric')

    if direction == 'range':
        lo, hi = cp.get('min_val'), cp.get('max_val')
        if lo is None or hi is None:
            return dict(unscored, reason='range_bounds_unset')
        if lo > hi:
            raise PolicyError('min_val is above max_val')
        lo_t, hi_t = lo - lo * tol / 100.0, hi + hi * tol / 100.0
        if lo_t <= actual <= hi_t:
            return {'status': C, 'achievement_pct': 100.0, 'score_pct': 100.0,
                    'threshold': (lo_t, hi_t), 'reason': None}
        # outside the band: measure against the bound that was missed
        near, dirn = (lo, 'higher_better') if actual < lo_t else (hi, 'lower_better')
        ach = _achievement(actual, near, dirn)
        return {'status': NC, 'achievement_pct': ach, 'score_pct': min(ach, 100.0),
                'threshold': (lo_t, hi_t), 'reason': None}

    target = cp.get('target_val')
    if target is None:
        return dict(unscored, reason='target_unset')     # D11: no re-parsing of free text
    thr = _threshold(target, direction, tol)
    ok = actual <= thr if direction == 'lower_better' else actual >= thr
    ach = _achievement(actual, target, direction)
    return {'status': C if ok else NC, 'achievement_pct': ach,
            'score_pct': min(ach, 100.0), 'threshold': thr, 'reason': None}


def _achievement(actual, target, direction):
    """Uncapped achievement as a percentage of the target (policy 3.5).

    A zero target is a real case ("0 accidents", "0 rejections") and is not a
    division to attempt: meeting it is 100 %, missing it by anything is 0 %.
    """
    if direction == 'lower_better':
        if target == 0:
            return 100.0 if actual <= 0 else 0.0
        if actual <= 0:
            return 100.0          # nothing at all, against a target that allows some
        return round(target / actual * 100.0, 2)
    if target == 0:
        return 100.0 if actual >= 0 else 0.0
    return round(actual / target * 100.0, 2)


# ── weights (policy 3.4) ────────────────────────────────────────────────────

WEIGHT_TOTAL = 100.0
_WEIGHT_EPS = 0.01      # weights are stored as REAL; 33.33 x 3 must be allowed to pass


def resolve_weights(cps):
    """Weight per cp id: the stored weight, or an equal share when none is set.

    Equal shares reproduce today's behaviour exactly, so approving the policy moves
    no figure until somebody sets a weight (policy 3.4). Mixing set and unset
    weights under one MP is not a thing the policy defines, so it is refused rather
    than half-guessed.
    """
    ids = [c['id'] for c in cps]
    if not ids:
        return {}
    set_ = {c['id']: float(c['weight']) for c in cps if c.get('weight') is not None}
    if not set_:
        return {i: WEIGHT_TOTAL / len(ids) for i in ids}
    if len(set_) != len(ids):
        raise PolicyError('every CP under an MP needs a weight once any of them has one; '
                          'missing: ' + ', '.join(i for i in ids if i not in set_))
    return set_


def check_weights(cps):
    """The validation the Phase 2 gate requires: the sum must be 100, exactly.

    Returns the weight map. Raises PolicyError naming the actual sum, which is what
    the UI shows; it never rescales (policy 3.4 rejects option (c)).
    """
    w = resolve_weights(cps)
    total = sum(w.values())
    if abs(total - WEIGHT_TOTAL) > _WEIGHT_EPS:
        raise PolicyError(f'weights must total {WEIGHT_TOTAL:g}, not {total:g}')
    for cp_id, v in w.items():
        if v < 0:
            raise PolicyError(f'weight of {cp_id} is negative')
    return w


# ── roll-up (policy 3.7, OD-S4 a) ───────────────────────────────────────────

#: `scored`, `pending` and `missing` count results, and `expected` is their sum,
#: so every counter a screen prints is in the same unit. `compliant` and
#: `non_compliant` split the scored results by outcome: they are counts of what
#: happened, never the numerator of a percentage — dividing them was the volume
#: formula the gate rejected, and the browser held four more copies of it (D10).
Rolled = collections.namedtuple(
    'Rolled', 'score_pct rag scored missing pending expected submission_pct '
              'compliant non_compliant')


def roll_up(items):
    """Weighted mean of the level below (policy 3.7).

    `items` are mappings with `score_pct` (None when not scored), `weight`, and
    `status`. Volume and record counts deliberately play no part: a CP with 10,000
    records must not decide the figure by itself (why option (b) was rejected).

    The two figures of policy 3.3 come back together, always: `score_pct` over the
    rows that were scored, and `submission_pct` over the rows that were expected.
    A missing month lowers the second, never the first, and never silently
    improves either. A row that was submitted but cannot be scored yet counts as
    submitted — an unset tolerance is the policy's gap, not the employee's.
    """
    num = den = 0.0
    scored = missing = pending = compliant = non_compliant = 0
    for it in items:
        w = float(it.get('weight') or 0.0)
        st = it.get('status')
        if st == MISSING:
            missing += 1
            continue
        if it.get('score_pct') is None:
            pending += 1
            continue
        scored += 1
        if st == C:
            compliant += 1
        elif st == NC:
            non_compliant += 1
        num += float(it['score_pct']) * w
        den += w
    expected = scored + pending + missing
    score = round(num / den, 2) if den else None
    return Rolled(score_pct=score, rag=rag(score), scored=scored, missing=missing,
                  pending=pending, expected=expected,
                  submission_pct=round((scored + pending) / expected * 100.0, 2)
                  if expected else None,
                  compliant=compliant, non_compliant=non_compliant)
