"""Phase 2: the scoring engine, the structured CP migration, and the one figure
every report reads.

Every test names the policy clause or defect it holds down. The policy is
MPCP_SCORING_POLICY.md, approved 2026-12-28 (OD-S1 c, OD-S2 a, OD-S3 a, OD-S4 a).
"""
import io
import json
import os
import re
import tokenize

import pytest

from conftest import ROOT, dept_db, login
from database.migrations import m0008_scoring as mig
from services import scoring_service as sc

HIGHER = {'id': 'c1', 'direction': 'higher_better', 'target_val': 100.0, 'tolerance_pct': 5.0}
LOWER = {'id': 'c2', 'direction': 'lower_better', 'target_val': 15.0, 'tolerance_pct': 5.0}


# ── tolerance: OD-S1 (c), no default and no fallback ────────────────────────

def test_an_unset_tolerance_never_falls_back_to_the_old_five_percent():
    """OD-S1 (c). The deleted calc_status would have called 96/100 compliant."""
    r = sc.score_row(96, dict(HIGHER, tolerance_pct=None))
    assert r['status'] == sc.PENDING_POLICY
    assert r['reason'] == 'tolerance_unset'
    assert r['score_pct'] is None and r['achievement_pct'] is None


def test_a_zero_tolerance_is_explicit_and_is_not_the_same_as_unset():
    """policy 3.2: 0 means the target is the threshold; it is stored, not NULL."""
    assert sc.score_row(100, dict(HIGHER, tolerance_pct=0))['status'] == sc.C
    assert sc.score_row(99.99, dict(HIGHER, tolerance_pct=0))['status'] == sc.NC
    assert sc.score_row(99.99, dict(HIGHER, tolerance_pct=0))['score_pct'] is not None


def test_tolerance_widens_the_threshold_in_the_direction_that_helps():
    assert sc.score_row(95, HIGHER)['threshold'] == 95.0
    assert sc.score_row(15, LOWER)['threshold'] == pytest.approx(15.75)
    assert sc.score_row(15.75, LOWER)['status'] == sc.C
    assert sc.score_row(15.8, LOWER)['status'] == sc.NC


def test_a_negative_tolerance_is_a_policy_error_not_a_score():
    with pytest.raises(sc.PolicyError):
        sc.score_row(96, dict(HIGHER, tolerance_pct=-5))


# ── the C/NC rule: D1, D11 ──────────────────────────────────────────────────

def test_a_missing_actual_is_never_a_silent_compliant():
    """D1: the old calc_status returned 'C' for an unparseable actual."""
    for bad in (None, '', 'n/a'):
        r = sc.score_row(bad, HIGHER)
        assert r['status'] == sc.PENDING_POLICY, bad
        assert r['score_pct'] is None, bad


def test_direction_comes_from_the_cp_not_from_sniffing_the_unit():
    """D11/3.1: a CP with no direction is not scored by guessing."""
    r = sc.score_row(96, {'id': 'c', 'target_val': 100.0, 'tolerance_pct': 5.0})
    assert r['reason'] == 'direction_unset'


def test_a_cp_whose_target_could_not_be_parsed_is_not_scored():
    """D11: no module re-parses the free text, so a NULL target blocks scoring."""
    assert sc.score_row(96, dict(HIGHER, target_val=None))['reason'] == 'target_unset'


def test_a_zero_target_is_met_or_missed_never_divided_by():
    """'0 accidents' is a real target. policy 3.5."""
    zero = {'id': 'z', 'direction': 'lower_better', 'target_val': 0.0, 'tolerance_pct': 0}
    assert sc.score_row(0, zero) == {'status': sc.C, 'achievement_pct': 100.0,
                                     'score_pct': 100.0, 'threshold': 0.0, 'reason': None}
    miss = sc.score_row(2, zero)
    assert miss['status'] == sc.NC and miss['achievement_pct'] == 0.0


def test_overachievement_is_recorded_in_full_and_capped_only_for_roll_up():
    """policy 3.5: both numbers are kept."""
    r = sc.score_row(300, HIGHER)
    assert r['achievement_pct'] == 300.0
    assert r['score_pct'] == 100.0


def test_a_range_cp_is_compliant_inside_its_band_and_scored_against_the_bound_it_missed():
    band = {'id': 'r', 'direction': 'range', 'min_val': 80.0, 'max_val': 90.0, 'tolerance_pct': 0}
    assert sc.score_row(85, band)['status'] == sc.C
    assert sc.score_row(85, band)['achievement_pct'] == 100.0
    low = sc.score_row(40, band)
    assert low['status'] == sc.NC and low['achievement_pct'] == 50.0
    assert sc.score_row(85, dict(band, min_val=None))['reason'] == 'range_bounds_unset'
    with pytest.raises(sc.PolicyError):
        sc.score_row(85, dict(band, min_val=95.0, max_val=90.0))


# ── RAG bands: policy 3.6, D20 ──────────────────────────────────────────────

def test_zero_percent_is_red_and_only_a_missing_score_is_grey():
    """D20: index.html rendered 0 % grey, i.e. as 'no data'."""
    assert sc.rag(0) == 'red'
    assert sc.rag(None) == 'grey'
    assert [sc.rag(v) for v in (95, 94.99, 80, 79.99)] == ['green', 'amber', 'amber', 'red']


# ── weights: OD-S3 (a) ──────────────────────────────────────────────────────

def test_unset_weights_reproduce_todays_equal_treatment_exactly():
    """policy 3.4: approving the policy moves no figure until a weight is set."""
    cps = [{'id': 'a', 'weight': None}, {'id': 'b', 'weight': None}, {'id': 'c', 'weight': None}]
    w = sc.check_weights(cps)
    assert set(w.values()) == {100 / 3}
    plain = [{'score_pct': p, 'weight': w[i], 'status': sc.C}
             for i, p in zip('abc', (100.0, 60.0, 90.0))]
    assert sc.roll_up(plain).score_pct == pytest.approx(83.33, abs=0.01)


def test_weights_must_total_one_hundred_and_are_never_rescaled():
    """policy 3.4 rejects option (c): a wrong sum is an error naming the sum."""
    with pytest.raises(sc.PolicyError, match='not 90'):
        sc.check_weights([{'id': 'a', 'weight': 50}, {'id': 'b', 'weight': 40}])
    assert sc.check_weights([{'id': 'a', 'weight': 50}, {'id': 'b', 'weight': 50}]) == \
        {'a': 50.0, 'b': 50.0}


def test_thirds_entered_by_hand_are_accepted():
    assert sc.check_weights([{'id': c, 'weight': v} for c, v in
                             zip('abc', (33.33, 33.33, 33.34))])


def test_mixing_set_and_unset_weights_under_one_mp_is_refused():
    with pytest.raises(sc.PolicyError, match='missing: b'):
        sc.check_weights([{'id': 'a', 'weight': 100}, {'id': 'b', 'weight': None}])


def test_a_negative_weight_is_refused():
    with pytest.raises(sc.PolicyError):
        sc.check_weights([{'id': 'a', 'weight': 150}, {'id': 'b', 'weight': -50}])


# ── roll-up: OD-S4 (a) ──────────────────────────────────────────────────────

def test_the_roll_up_is_the_weighted_mean_of_the_level_below():
    """policy 3.7, the worked example put to the owner at the gate."""
    items = [{'score_pct': 100.0, 'weight': 40, 'status': sc.C},
             {'score_pct': 60.0, 'weight': 40, 'status': sc.NC},
             {'score_pct': 90.0, 'weight': 20, 'status': sc.C}]
    r = sc.roll_up(items)
    assert r.score_pct == 82.0 and r.rag == 'amber'


def test_a_high_volume_cp_cannot_decide_the_roll_up_by_itself():
    """Why option (b) was rejected: record counts play no part in the figure."""
    items = [{'score_pct': 98.0, 'weight': 50, 'status': sc.C, 'total': 10000},
             {'score_pct': 30.0, 'weight': 50, 'status': sc.NC, 'total': 10}]
    assert sc.roll_up(items).score_pct == 64.0


def test_a_missed_month_lowers_submissions_and_leaves_the_score_alone():
    """OD-S2 (a): never silently C, never silently 0, never silently improving."""
    submitted = [{'score_pct': 90.0, 'weight': 100, 'status': sc.C}]
    before = sc.roll_up(submitted)
    after = sc.roll_up(submitted + [{'score_pct': None, 'weight': 100, 'status': sc.MISSING}])
    assert after.score_pct == before.score_pct == 90.0
    assert (after.missing, after.expected, after.submission_pct) == (1, 2, 50.0)


def test_not_submitting_anything_scores_nothing_rather_than_one_hundred_percent():
    """D1 at the roll-up: the old reports counted only the rows that existed."""
    r = sc.roll_up([{'score_pct': None, 'weight': 100, 'status': sc.MISSING}] * 3)
    assert r.score_pct is None and r.rag == 'grey'
    assert r.submission_pct == 0.0


def test_a_row_that_cannot_be_scored_still_counts_as_submitted():
    """policy 3.6: an unset tolerance is the policy's gap, not the employee's."""
    r = sc.roll_up([{'score_pct': 90.0, 'weight': 50, 'status': sc.C},
                    {'score_pct': None, 'weight': 50, 'status': sc.PENDING_POLICY}])
    assert r.score_pct == 90.0 and r.pending == 1
    assert r.submission_pct == 100.0


# ── the migration: D11, OD-S1 (c), OD-S6 ────────────────────────────────────
#
# The migration backfills CPs that existed before it ran, so these tests create
# legacy rows — free-text target, no structured fields — and then back-fill them.
# Demo CPs are seeded after the runner, with the structured fields a CP created
# today must carry (policy 3.1), so they are not what this migration is for.

LEGACY = [('cpL1', 'A-CP-L1', '95%', 'higher_better', 95.0, '%'),
          ('cpL2', 'A-CP-L2', '3 Days', 'lower_better', 3.0, 'Days'),
          ('cpL3', 'A-CP-L3', '12 Hours', 'lower_better', 12.0, 'Hours'),
          ('cpL4', 'A-CP-L4', '500 Trips', 'higher_better', 500.0, 'Trips')]


def _legacy(db, rows):
    """CPs as they look before migration 0008: free text only."""
    for cp_id, ref, target, *_ in rows:
        db.execute('INSERT INTO cps(id,ref,title,target,freq,source,mp_id) VALUES(?,?,?,?,?,?,?)',
                   (cp_id, ref, 'legacy cp', target, 'Monthly', 'Manual', 'mpA1'))
    db.commit()


def _issues(db, cp_id):
    return {r[0] for r in db.execute(
        'SELECT issue FROM migration_report WHERE migration=8 AND row_id=?', (cp_id,))}


def test_the_migration_seeds_a_direction_and_flags_every_one_for_review(env):
    """OD-S6: the unit heuristic seeds it, then the owner confirms it."""
    db = dept_db('demo_a')
    _legacy(db, LEGACY)
    mig.department(db, {})
    db.commit()
    for cp_id, ref, _, direction, target_val, unit in LEGACY:
        row = db.execute('SELECT direction, target_val, unit FROM cps WHERE id=?',
                         (cp_id,)).fetchone()
        assert (row['direction'], row['target_val'], row['unit']) == (direction, target_val, unit), ref
        assert 'direction_seeded' in _issues(db, cp_id), ref
    db.close()


def test_every_backfilled_cp_starts_with_an_unset_tolerance_and_no_weight(env):
    """OD-S1 (c): the migration assigns no tolerance, not even the old 5 %."""
    db = dept_db('demo_a')
    _legacy(db, LEGACY)
    mig.department(db, {})
    db.commit()
    for cp_id, ref, *_ in LEGACY:
        row = db.execute('SELECT tolerance_pct, weight FROM cps WHERE id=?', (cp_id,)).fetchone()
        assert row['tolerance_pct'] is None, ref
        assert row['weight'] is None, ref
        assert 'tolerance_unset' in _issues(db, cp_id), ref
    db.close()


def test_a_backfilled_cp_cannot_be_scored_until_its_tolerance_is_set(env):
    """The two halves meeting: the migration leaves it unset, the engine refuses it."""
    db = dept_db('demo_a')
    _legacy(db, LEGACY[:1])
    mig.department(db, {})
    db.commit()
    cp = dict(db.execute('SELECT * FROM cps WHERE id=?', ('cpL1',)).fetchone())
    assert sc.score_row(96, cp)['reason'] == 'tolerance_unset'
    db.execute("UPDATE cps SET tolerance_pct=5 WHERE id='cpL1'")
    db.commit()
    cp = dict(db.execute('SELECT * FROM cps WHERE id=?', ('cpL1',)).fetchone())
    assert sc.score_row(96, cp)['status'] == sc.C
    db.close()


def test_the_migration_parses_a_target_once_and_reports_what_it_cannot_read(env):
    """D11: '5-10 Days' became 510 and '95% / 3 Days' became 953 under the old parser."""
    db = dept_db('demo_a')
    bad = [('cpBad1', 'A-CP-R', '5-10 Days', 'target_unparsed'),
           ('cpBad2', 'A-CP-K', '95% / 3 Days', 'target_unparsed'),
           ('cpBad3', 'A-CP-E', '', 'target_unparsed'),
           ('cpBad4', 'A-CP-N', '7', 'unit_missing')]
    _legacy(db, bad)
    mig.department(db, {})
    db.commit()
    for cp_id, ref, target, issue in bad:
        row = db.execute('SELECT target, target_val FROM cps WHERE id=?', (cp_id,)).fetchone()
        assert row['target'] == target, ref          # the original text is untouched
        assert issue in _issues(db, cp_id), ref
    vals = {i: db.execute('SELECT target_val FROM cps WHERE id=?', (i,)).fetchone()[0]
            for i, *_ in bad}
    assert vals == {'cpBad1': None, 'cpBad2': None, 'cpBad3': None, 'cpBad4': 7.0}
    db.close()


def test_running_the_migration_again_changes_nothing(env):
    """The runner may re-apply it; it must not re-report or overwrite a decision."""
    db = dept_db('demo_a')
    _legacy(db, LEGACY[:2])
    mig.department(db, {})
    db.execute("UPDATE cps SET tolerance_pct=5, direction='range' WHERE id='cpL1'")
    db.commit()
    before = db.execute('SELECT COUNT(*) FROM migration_report WHERE migration=8').fetchone()[0]
    mig.department(db, {})
    db.commit()
    after = db.execute('SELECT COUNT(*) FROM migration_report WHERE migration=8').fetchone()[0]
    assert after == before
    kept = db.execute("SELECT tolerance_pct, direction FROM cps WHERE id='cpL1'").fetchone()
    assert (kept['tolerance_pct'], kept['direction']) == (5.0, 'range')
    db.close()


def test_a_cp_created_today_already_carries_its_scoring_rule(env):
    """policy 3.1: demo seeds what the create form will require in checkpoint 2c."""
    db = dept_db('demo_a')
    cps = [dict(r) for r in db.execute("SELECT * FROM cps WHERE mp_id='mpA1'")]
    assert all(c['direction'] and c['tolerance_pct'] is not None for c in cps)
    assert sc.check_weights(cps) == {'cpA1': 60.0, 'cpA2': 40.0}
    db.close()


# ═══ checkpoint 2b: one figure everywhere (D10, D19, D20) ═══════════════════

from services import aggregation_service as agg  # noqa: E402


def _perf(db, emp_id, emp_code, cp_id, cp_ref, pkey, actual, **kw):
    month = agg._month_of(pkey)
    db.execute(
        'INSERT INTO perf(id,fy,bs_month,quarter,emp_id,emp_code,mp_id,mp_ref,cp_id,cp_ref,'
        'actual_val,unit,total,compliant,status,period_key,source) '
        'VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
        (f'p{emp_id}{cp_id}{pkey}'.replace('/', ''), pkey.split('/')[0], month,
         kw.get('quarter', 'Q1'), emp_id, emp_code, 'mpA1', 'A-MP-1', cp_id, cp_ref,
         actual, kw.get('unit', '%'), kw.get('total', 10), kw.get('compliant', 10),
         kw.get('status', 'C'), pkey, 'manual'))


FY = '2083-84'
M1, M2 = f'{FY}/M01', f'{FY}/M02'


def test_load_joins_each_row_to_the_cp_definition_that_scores_it(env):
    db = dept_db('demo_a')
    _perf(db, 'A2', 'A-002', 'cpA1', 'A-CP-1', M1, 91.2)   # 96 % of the 95 target
    db.commit()
    row = agg.score(agg.load(db, fys=[FY]))[0]
    assert row['direction'] == 'higher_better' and row['tolerance_pct'] == 5.0
    assert row['status'] == sc.C and row['score_pct'] == 96.0
    db.close()


def test_a_row_whose_cp_was_deleted_still_appears_and_is_not_scored(env):
    """History stays reportable; it just carries no rule to be scored by."""
    db = dept_db('demo_a')
    _perf(db, 'A2', 'A-002', 'cpGone', 'A-CP-X', M1, 96.0)
    db.commit()
    rows = agg.score(agg.load(db, fys=[FY]))
    assert len(rows) == 1
    assert rows[0]['status'] == sc.PENDING_POLICY
    db.close()


# ── expected submissions: OD-S2 (a) ─────────────────────────────────────────

def test_expected_periods_follow_the_cp_frequency():
    assert len(agg.expected_periods(FY, 'Monthly')) == 12
    assert len(agg.expected_periods(FY, 'Daily')) == 12
    quarters = agg.expected_periods(FY, 'Quarterly')
    assert len(quarters) == 4
    assert [len(keys) for _b, keys in quarters] == [3, 3, 3, 3]
    assert len(agg.expected_periods(FY, 'Annual')) == 1


def test_a_quarterly_cp_is_satisfied_by_a_result_in_any_month_of_the_quarter(env):
    db = dept_db('demo_a')
    db.execute("UPDATE cps SET freq='Quarterly' WHERE id='cpA1'")
    _perf(db, 'A3', 'A-003', 'cpA1', 'A-CP-1', M2, 96.0)   # 2nd month of Q1
    db.commit()
    rows = agg.with_missing(db, agg.score(agg.load(db, fys=[FY])), [FY])
    a3 = [r for r in rows if r['emp_id'] == 'A3' and r['cp_id'] == 'cpA1']
    assert len([r for r in a3 if r['status'] == sc.MISSING]) == 3   # Q2, Q3, Q4
    db.close()


def test_a_month_with_no_result_becomes_a_missing_row_carrying_its_group_fields(env):
    """D1/OD-S2: before this, an absent month simply did not appear."""
    db = dept_db('demo_a')
    _perf(db, 'A3', 'A-003', 'cpA1', 'A-CP-1', M1, 96.0)
    db.commit()
    rows = agg.with_missing(db, agg.score(agg.load(db, fys=[FY])), [FY])
    miss = [r for r in rows if r['status'] == sc.MISSING and r['emp_id'] == 'A3']
    assert len(miss) == 11                       # 12 months, one submitted
    assert all(r['emp_code'] == 'A-003' and r['cp_ref'] == 'A-CP-1' for r in miss)
    assert all(r['bs_month'] and r['mp_ref'] == 'A-MP-1' for r in miss)
    db.close()


def test_an_assignment_that_starts_midyear_is_not_missing_before_it_existed(env):
    db = dept_db('demo_a')
    db.execute("UPDATE cp_assignments SET valid_from=? WHERE cp_id='cpA1' AND emp_id='A3'",
               ({m: lo for m, lo, _hi in agg.cal.month_bounds(FY)}['Poush'],))
    db.commit()
    rows = agg.with_missing(db, [], [FY])
    a3 = [r for r in rows if r['emp_id'] == 'A3' and r['cp_id'] == 'cpA1']
    assert len(a3) == 7                          # Poush (6th) .. Ashadh (12th)
    assert min(r['period_key'] for r in a3) == f'{FY}/M06'
    db.close()


def test_not_submitting_anything_yields_no_score_rather_than_a_full_one(env):
    """The defect in one line: empty used to mean perfect."""
    db = dept_db('demo_a')
    rows = agg.with_missing(db, [], [FY])
    r = agg.aggregate(rows, ('fy',))[(FY,)]
    assert r.score_pct is None and r.submission_pct == 0.0
    assert r.missing > 0
    db.close()


# ── one figure everywhere: D10 ──────────────────────────────────────────────

def test_the_same_employee_shows_one_figure_whichever_grouping_asks(env):
    """D10: the volume and status-share formulas disagreed on exactly this."""
    db = dept_db('demo_a')
    _perf(db, 'A2', 'A-002', 'cpA1', 'A-CP-1', M1, 91.2, total=10000, compliant=9600)
    _perf(db, 'A2', 'A-002', 'cpA2', 'A-CP-2', M1, 3.0, total=10, compliant=10, unit='Days')
    db.commit()
    rows = agg.score(agg.load(db, fys=[FY], emp_ids=['A2']))
    by_emp = agg.aggregate(rows, ('emp_code',))[('A-002',)]
    by_fy = agg.aggregate(rows, ('fy',))[(FY,)]
    by_mp = agg.aggregate(rows, ('mp_ref',))[('A-MP-1',)]
    assert by_emp.score_pct == by_fy.score_pct == by_mp.score_pct
    # CP-1 at 96 % with weight 60, CP-2 at 100 % with weight 40
    assert by_emp.score_pct == pytest.approx(97.6)
    db.close()


def test_record_volume_does_not_move_the_figure(env):
    """Why the volume formula was rejected: 10,000 rows must not outvote 10."""
    db = dept_db('demo_a')
    _perf(db, 'A2', 'A-002', 'cpA1', 'A-CP-1', M1, 91.2, total=10000, compliant=9600)
    _perf(db, 'A2', 'A-002', 'cpA2', 'A-CP-2', M1, 3.0, total=10, compliant=10, unit='Days')
    db.commit()
    before = agg.aggregate(agg.score(agg.load(db, fys=[FY], emp_ids=['A2'])), ('emp_code',))
    db.execute("UPDATE perf SET total=5, compliant=4 WHERE cp_id='cpA1'")
    db.commit()
    after = agg.aggregate(agg.score(agg.load(db, fys=[FY], emp_ids=['A2'])), ('emp_code',))
    assert before[('A-002',)].score_pct == after[('A-002',)].score_pct
    db.close()


def test_months_roll_up_as_the_equal_mean_of_their_cells(env):
    db = dept_db('demo_a')
    _perf(db, 'A3', 'A-003', 'cpA1', 'A-CP-1', M1, 95.0)   # 100 %
    _perf(db, 'A3', 'A-003', 'cpA1', 'A-CP-1', M2, 76.0)   # 80 %
    db.commit()
    rows = agg.score(agg.load(db, fys=[FY], emp_ids=['A3']))
    assert agg.aggregate(rows, ('emp_code',))[('A-003',)].score_pct == 90.0
    db.close()


def test_grouping_by_cp_needs_no_weights_and_counts_every_row_equally(env):
    db = dept_db('demo_a')
    _perf(db, 'A2', 'A-002', 'cpA1', 'A-CP-1', M1, 95.0)   # 100 %
    _perf(db, 'A3', 'A-003', 'cpA1', 'A-CP-1', M1, 57.0)   # 60 %
    db.commit()
    rows = agg.score(agg.load(db, fys=[FY]))
    assert agg.aggregate(rows, ('cp_ref',))[('A-CP-1',)].score_pct == 80.0
    db.close()


def test_a_half_weighted_mp_waits_for_its_weights_instead_of_being_guessed(env):
    """policy 3.4 rejects auto-normalising, so the cell is pending, not invented."""
    db = dept_db('demo_a')
    db.execute("UPDATE cps SET weight=NULL WHERE id='cpA2'")
    _perf(db, 'A2', 'A-002', 'cpA1', 'A-CP-1', M1, 96.0)
    _perf(db, 'A2', 'A-002', 'cpA2', 'A-CP-2', M1, 3.0, unit='Days')
    db.commit()
    r = agg.aggregate(agg.score(agg.load(db, fys=[FY], emp_ids=['A2'])), ('emp_code',))
    assert r[('A-002',)].score_pct is None
    assert r[('A-002',)].pending == 2
    db.close()


def test_period_keys_sort_in_bs_month_order_not_alphabetically(env):
    """D20: ORDER BY bs_month put Ashwin before Shrawan."""
    db = dept_db('demo_a')
    for pkey, val in ((f'{FY}/M01', 95.0), (f'{FY}/M02', 85.5), (f'{FY}/M12', 47.5)):
        _perf(db, 'A3', 'A-003', 'cpA1', 'A-CP-1', pkey, val)
    db.commit()
    keys = [r['period_key'] for r in agg.load(db, fys=[FY])]
    assert keys == sorted(keys)
    assert [agg._month_of(k) for k in keys] == ['Shrawan', 'Bhadra', 'Ashadh']
    db.close()


# ── the formulas are gone, not merely unused ────────────────────────────────

def test_the_page_holds_no_rag_thresholds_of_its_own():
    """policy 3.6: the bands lived in ~15 inline copies in index.html."""
    src = io.open(os.path.join(ROOT, 'index.html'), encoding='utf-8').read()
    inline = [ln.strip() for ln in src.split('\n')
              if re.search(r'>=\s*95\s*\?|>=\s*80\s*\?', ln)]
    assert inline == [], f'{len(inline)} inline RAG copies remain: {inline[:2]}'
    assert src.count('const RAG_GREEN = 95, RAG_AMBER = 80') == 1


def test_converted_reports_hold_no_percentage_formula_of_their_own():
    """D10: every converted endpoint reads the scoring service."""
    src = io.open(os.path.join(ROOT, 'app.py'), encoding='utf-8').read()
    for name in ('analytics_by_location', 'analytics_by_sector', 'employee_trend'):
        body = src[src.index(f'def {name}('):]
        body = body[:body.index('\n@app.route')]
        assert 'compliant/' not in body.replace(' ', ''), name
        assert "status='C'" not in body, name
        assert '_scored_rows' in body or 'aggs.' in body, name


def test_one_employee_shows_the_same_figure_on_every_converted_report(env):
    """The Phase 2 gate item: one figure per entity, whichever screen asks."""
    db = dept_db('demo_a')
    _perf(db, 'A3', 'A-003', 'cpA1', 'A-CP-1', M1, 91.2)
    db.commit()
    db.close()
    h = login('heada')
    trend = h.get(f'/api/analytics/employee_trend/A-003?fy={FY}').get_json()
    loc = h.get(f'/api/analytics/by_location?fy={FY}').get_json()
    sec = h.get(f'/api/analytics/by_sector?fy={FY}').get_json()
    month = trend['data'][FY]['Shrawan']
    assert month['score_pct'] == 96.0
    # nobody in demo A has a location or sector link, and A-003's row is the only
    # scored one, so the 'Unassigned' group's figure is that same row's figure
    assert loc['Unassigned']['score_pct'] == 96.0
    assert sec['Unassigned']['score_pct'] == 96.0


def test_a_report_shows_the_score_and_the_submission_rate_together(env):
    """policy 3.3: a green score on an empty month is the failure mode this avoids."""
    db = dept_db('demo_a')
    _perf(db, 'A3', 'A-003', 'cpA1', 'A-CP-1', M1, 95.0)
    db.commit()
    db.close()
    fig = login('heada').get(f'/api/analytics/by_location?fy={FY}').get_json()['Unassigned']
    assert fig['score_pct'] == 100.0 and fig['rag'] == 'green'
    # demo A owes 36 results (3 CP assignments x 12 months) and exactly one arrived:
    # a green score sitting on a 2.78 % submission rate, which is the honest picture
    assert (fig['missing'], fig['expected']) == (35, 36)
    assert fig['submission_pct'] == pytest.approx(2.78)


def test_no_volume_or_status_share_formula_survives_in_app_py():
    """D10: both roll-up families are deleted, not merely unused.

    The SQL lives in string literals, so only the literals that actually query
    perf are checked: a docstring may name the formula it replaced, never run it.
    """
    path = os.path.join(ROOT, 'app.py')
    with tokenize.open(path) as fh:
        sql = ' '.join(t.string for t in tokenize.generate_tokens(fh.readline)
                       if t.type == tokenize.STRING and 'FROM perf' in t.string)
    for banned in ('SUM(compliant)', 'SUM(total)', "SUM(CASE WHEN status='C'",
                   "SUM(CASE WHEN p.status='C'"):
        assert banned not in sql, f'{banned} still queries a figure out of perf'


def test_a_staff_report_names_no_colleague_through_their_missing_months(env):
    """OD6 and the 2b leak it nearly caused: get_db() scopes `perf` with a TEMP
    VIEW, but the expectation side reads cp_assignments, which no view covers."""
    db = dept_db('demo_a')
    _perf(db, 'A2', 'A-002', 'cpA1', 'A-CP-1', M1, 91.2)
    _perf(db, 'A3', 'A-003', 'cpA1', 'A-CP-1', M1, 76.0)
    db.commit()
    db.close()
    staff = login('staffa')          # linked to employee A2 / A-002
    summ = staff.get(f'/api/analytics/summary?fys={FY}').get_json()
    assert {c for per_fy in summ['by_emp'].values() for c in per_fy} == {'A-002'}
    loc = staff.get(f'/api/analytics/by_location?fy={FY}').get_json()
    # A-002 owns two CPs: 24 expected, 1 filed. A-003's 12 must not be in here.
    assert loc['Unassigned']['expected'] == 24
    assert loc['Unassigned']['score_pct'] == 96.0
    trend = staff.get(f'/api/analytics/employee_trend/A-003?fy={FY}').get_json()
    assert all(v is None or v['score_pct'] is None
               for v in trend['data'].get(FY, {}).values())


# ── 2b-2: the browser stops computing (D10, D20) ────────────────────────────

def test_the_page_holds_no_roll_up_formula_of_its_own():
    """D10. complianceSummary() was the third implementation of the volume
    share and the Dashboard, Reports, Locations and Sectors screens each totalled
    the cached rows for themselves. Nothing may divide a figure in the browser."""
    src = io.open(os.path.join(ROOT, 'index.html'), encoding='utf-8').read()
    assert 'function complianceSummary' not in src
    for banned in ("r.compliant||(r.status==='C'?1:0)",   # the volume numerator
                   "s+(r.total||1)", "a+(r.total||1)"):   # and its denominator
        assert banned.replace(' ', '') not in src.replace(' ', ''), banned
    # the MP master's typed counts are no longer turned into a percentage either
    assert 'kpi_c/mp.kpi_total' not in src.replace(' ', '')
    assert len(re.findall(r'const fig\s*=\s*\(group', src)) == 1
    # Every division by 100 left in the page belongs to an entry form, where it
    # is one record's own share of what was typed, not a roll-up across entities.
    entry = {'autoCalcPct', 'qeSubmit', 'qeAutoCalc'}
    fn, stray = '?', []
    for line in src.split('\n'):
        m = re.match(r'\s*(?:async )?function (\w+)\(', line)
        if m:
            fn = m.group(1)
        if re.search(r'\*\s*100', line) and fn not in entry:
            stray.append(f'{fn}: {line.strip()}')
    assert stray == [], f'a percentage is being computed in the browser: {stray}'


def test_the_page_asks_only_for_analytics_routes_that_exist():
    """2b-1 converted summary_yoy and the YoY tab kept reading keys it no longer
    returned; the tab showed NaN until 2b-2 noticed. A screen may not call an
    analytics endpoint this app does not serve."""
    import app as mpcp
    served = {r.rule for r in mpcp.app.url_map.iter_rules()}
    src = io.open(os.path.join(ROOT, 'index.html'), encoding='utf-8').read()
    asked = {m.group(1) for m in re.finditer(r"'(/api/analytics/[a-z_/]+)", src)}
    missing = {p for p in asked
               if p not in served and not any(r.startswith(p + '/') for r in served)}
    assert missing == set(), f'the page calls routes that are gone: {missing}'


def test_a_month_filed_in_full_is_not_reported_as_half_submitted(env):
    """The counters count results, not cells. A cell holding two scored CPs is
    one vote on the score and two submitted results on the submission rate."""
    db = dept_db('demo_a')
    _perf(db, 'A2', 'A-002', 'cpA1', 'A-CP-1', M1, 91.2)
    _perf(db, 'A2', 'A-002', 'cpA2', 'A-CP-2', M1, 3.0, unit='Days')
    db.commit()
    r = agg.aggregate(agg.score(agg.load(db, fys=[FY], emp_ids=['A2'])), ('fy',))[(FY,)]
    assert (r.scored, r.expected, r.submission_pct) == (2, 2, 100.0)
    assert (r.compliant, r.non_compliant) == (2, 0)
    db.close()


def test_every_grouping_returns_the_outcome_counts_with_the_figure(env):
    """The screens show ✓/✗ beside the score; both come from the one roll-up."""
    db = dept_db('demo_a')
    _perf(db, 'A2', 'A-002', 'cpA1', 'A-CP-1', M1, 91.2)    # 96 % -> C
    _perf(db, 'A2', 'A-002', 'cpA2', 'A-CP-2', M1, 9.0, unit='Days')  # 3 days target -> NC
    db.commit()
    db.close()
    summ = login('heada').get(f'/api/analytics/summary?fys={FY}').get_json()
    for group in ('by_fy', 'by_month', 'by_mp', 'by_cp', 'by_emp', 'by_loc', 'by_sector'):
        assert group in summ, group
    cp1 = summ['by_cp'][FY]['A-CP-1']
    cp2 = summ['by_cp'][FY]['A-CP-2']
    assert (cp1['compliant'], cp1['non_compliant']) == (1, 0)
    assert (cp2['compliant'], cp2['non_compliant']) == (0, 1)


def test_a_profile_shows_the_owner_s_own_figure_for_an_mp_not_the_department_s(env):
    """openProfile filtered the cached rows by mp_ref alone, so an employee's
    own MP tree showed everyone's results for an MP they happen to own."""
    db = dept_db('demo_a')
    _perf(db, 'A2', 'A-002', 'cpA1', 'A-CP-1', M1, 95.0)    # 100 %
    _perf(db, 'A3', 'A-003', 'cpA1', 'A-CP-1', M1, 76.0)    # 80 %
    db.commit()
    db.close()
    summ = login('heada').get(f'/api/analytics/summary?fys={FY}').get_json()
    assert summ['by_emp_mp'][FY]['A-002']['A-MP-1']['score_pct'] == 100.0
    assert summ['by_emp_mp'][FY]['A-003']['A-MP-1']['score_pct'] == 80.0
    # and the MP's own figure is still the equal mean of both cells
    assert summ['by_mp'][FY]['A-MP-1']['score_pct'] == 90.0


def test_the_mp_master_no_longer_derives_a_percentage_from_its_typed_counts(env):
    """The typed kpi_c/kpi_total was a fifth figure for an MP, shown as its
    headline number while the scored figure sat underneath as a footnote."""
    mps = login('heada').get('/api/mps').get_json()
    assert mps, 'demo A has MPs'
    assert all('pct' not in mp for mp in mps)
    assert all('kpi_total' in mp for mp in mps), 'the typed counts are kept'


def test_every_figure_producing_route_answers_with_the_policy_figures(env):
    """No test walked the rollups and exports, so a helper change could 500 one
    of them unnoticed — `_counts` was in four of these and `_RAG_HEX` in a fifth."""
    db = dept_db('demo_a')
    _perf(db, 'A2', 'A-002', 'cpA1', 'A-CP-1', M1, 91.2)
    _perf(db, 'A3', 'A-003', 'cpA1', 'A-CP-1', M2, 76.0)
    db.commit()
    db.close()
    h = login('heada')
    for path in (f'/api/analytics/summary?fys={FY}',
                 f'/api/analytics/by_location?fy={FY}',
                 f'/api/analytics/by_sector?fy={FY}',
                 f'/api/analytics/employee_trend/A-003?fy={FY}',
                 f'/api/analytics/widget?fy={FY}&metric=overall',
                 f'/api/analytics/widget?fy={FY}&metric=by_month',
                 f'/api/analytics/widget?fy={FY}&metric=by_mp',
                 f'/api/analytics/widget?fy={FY}&metric=by_emp',
                 f'/api/hod/rollup?fy={FY}',
                 '/api/cascade/tree',
                 f'/api/export/org_tree_html?fy={FY}',
                 f'/api/export/team_mpcp_excel?fy={FY}',
                 f'/api/export/sector_summary_excel?fy={FY}'):
        assert h.get(path).status_code == 200, path
    widget = h.get(f'/api/analytics/widget?fy={FY}&metric=overall').get_json()
    assert widget['summary']['score_pct'] == 88.0        # (96 + 80) / 2
    assert widget['summary']['compliant'] == 1 and widget['summary']['non_compliant'] == 1


def test_a_report_with_no_fy_filter_still_knows_what_was_missing(env):
    """`with_missing` derives what is absent per FY, so an unfiltered report used
    to return only the rows that exist — every screen then showed a 100 %
    submission rate, silently cancelling OD-S2 (a). The page loads
    /api/analytics/summary with no filter, so this was every screen."""
    db = dept_db('demo_a')
    _perf(db, 'A2', 'A-002', 'cpA1', 'A-CP-1', M1, 91.2)
    db.commit()
    db.close()
    h = login('heada')
    unfiltered = h.get('/api/analytics/summary').get_json()['by_fy'][FY]
    filtered = h.get(f'/api/analytics/summary?fys={FY}').get_json()['by_fy'][FY]
    assert unfiltered == filtered
    assert (unfiltered['missing'], unfiltered['expected']) == (35, 36)
    assert unfiltered['submission_pct'] == pytest.approx(2.78)
    # the same holds for the grouped figures the screens actually read
    assert h.get('/api/analytics/summary').get_json()['by_cp'][FY]['A-CP-2']['missing'] == 12


# ═══ checkpoint 2c: entry, validation and import (D1, D9, D11, D12, N3, N4) ══

def _cp_payload(**kw):
    """What a CP must now carry to be saved at all (policy 3.1/3.2)."""
    return {'ref': 'A-CP-NEW', 'title': 'new cp', 'direction': 'higher_better',
            'target_val': 95, 'unit': '%', 'tolerance_pct': 5, **kw}


def test_a_saved_result_is_scored_by_its_cp_not_by_the_deleted_guess(env):
    """D1/D11. A-CP-2's target is '3 Days' with tolerance 0, so 3.1 days misses it.
    calc_status read the direction off the word 'Days' and allowed +5 %, which
    called the same result compliant."""
    h = login('heada')
    r = h.post('/api/perf/quick', json={'date': '2026-11-10', 'emp_code': 'A-002',
                                        'cp_ref': 'A-CP-2', 'total': 10, 'compliant': 10,
                                        'actual_val': 3.1})
    assert r.status_code == 200, r.get_json()
    body = r.get_json()
    assert body['status'] == 'NC'                      # the deleted rule said C
    assert body['achievement_pct'] == pytest.approx(96.77)
    assert body['score_pct'] == pytest.approx(96.77)
    row = dept_db('demo_a').execute(
        'SELECT status, achievement_pct, score_pct, actual_val FROM perf').fetchone()
    assert (row['status'], row['actual_val']) == ('NC', 3.1)
    assert row['score_pct'] == pytest.approx(96.77)


def test_an_entry_with_no_actual_is_stored_unscored_rather_than_as_a_zero(env):
    """D1: `float(actual_val or 0)` turned silence into a measured zero, and the
    old calc_status returned 'C' for an unparseable actual."""
    h = login('heada')
    body = h.post('/api/perf/quick', json={'date': '2026-11-10', 'emp_code': 'A-002',
                                           'cp_ref': 'A-CP-1', 'total': 10,
                                           'compliant': 10}).get_json()
    assert body['status'] == sc.PENDING_POLICY
    assert body['score_pct'] is None and body['not_scored'] == 'no_actual'
    row = dept_db('demo_a').execute('SELECT actual_val, score_pct FROM perf').fetchone()
    assert row['actual_val'] is None and row['score_pct'] is None


def test_a_cp_with_no_tolerance_records_the_result_and_scores_nothing(env):
    """policy 3.2: the rule is missing, not the submission. The result still
    counts as submitted, so the gap shows up as 'not scored', never as NC."""
    db = dept_db('demo_a')
    db.execute("UPDATE cps SET tolerance_pct=NULL WHERE id='cpA1'")
    db.commit()
    db.close()
    h = login('heada')
    body = h.post('/api/perf/quick', json={'date': '2026-11-10', 'emp_code': 'A-002',
                                           'cp_ref': 'A-CP-1', 'total': 10, 'compliant': 10,
                                           'actual_val': 95}).get_json()
    assert body['status'] == sc.PENDING_POLICY and body['not_scored'] == 'tolerance_unset'
    fig = h.get(f'/api/analytics/summary?fys={FY}').get_json()['by_cp'][FY]['A-CP-1']
    assert fig['score_pct'] is None and fig['pending'] == 1
    assert fig['submission_pct'] is not None and fig['submission_pct'] > 0


def test_an_accumulated_month_is_judged_by_the_same_rule_as_a_first_entry(env):
    """An accumulated row had its own >= 95 % record-share rule, so the same CP
    was judged two different ways depending on how often it was filed."""
    h = login('heada')
    entry = {'date': '2026-11-10', 'emp_code': 'A-002', 'cp_ref': 'A-CP-2',
             'total': 10, 'compliant': 10, 'actual_val': 3.1}
    assert h.post('/api/perf/quick', json=entry).status_code == 200
    second = h.post('/api/perf/quick', json=dict(entry, actual_val=2.0)).get_json()
    assert second['accumulated'] and second['total'] == 20
    # every count is compliant, which the old record-share rule called C; the CP's
    # own rule looks at the actual, and 3.1 days still misses a 3-day target
    assert second['pct_compliant'] == 100.0
    assert second['status'] == 'NC'


# ── CP definition required on save: OD-S1 (c), OD-S3 (a) ───────────────────

def test_a_cp_cannot_be_created_without_a_tolerance(env):
    h = login('heada')
    d = _cp_payload()
    d.pop('tolerance_pct')
    r = h.post('/api/cps', json=d)
    assert r.status_code == 400 and r.get_json()['code'] == 'tolerance_required'
    assert 'no default' in r.get_json()['detail']


def test_a_cp_cannot_be_created_without_a_direction(env):
    h = login('heada')
    d = _cp_payload()
    d.pop('direction')
    r = h.post('/api/cps', json=d)
    assert r.status_code == 400 and r.get_json()['code'] == 'direction_required'


def test_a_tolerance_of_zero_is_a_real_answer_and_not_a_blank(env):
    """policy 3.2: 0 means the target itself is the threshold."""
    h = login('heada')
    assert h.post('/api/cps', json=_cp_payload(tolerance_pct=0)).status_code == 200
    row = dept_db('demo_a').execute("SELECT tolerance_pct FROM cps WHERE ref='A-CP-NEW'").fetchone()
    assert row['tolerance_pct'] == 0


def test_a_range_cp_needs_both_of_its_bounds(env):
    h = login('heada')
    r = h.post('/api/cps', json=_cp_payload(direction='range', min_val=5))
    assert r.status_code == 400 and 'minimum and a maximum' in r.get_json()['detail']
    assert h.post('/api/cps', json=_cp_payload(direction='range', min_val=5, max_val=9)).status_code == 200


def test_editing_a_title_keeps_the_cp_s_scoring_definition(env):
    """A PUT that says nothing about the score must not clear it, and must not be
    refused for not repeating it."""
    h = login('heada')
    r = h.put('/api/cps/cpA1', json={'ref': 'A-CP-1', 'title': 'renamed', 'reason': 'typo'})
    assert r.status_code == 200, r.get_json()
    row = dept_db('demo_a').execute("SELECT title, direction, tolerance_pct, target_val "
                                    "FROM cps WHERE id='cpA1'").fetchone()
    assert row['title'] == 'renamed'
    assert (row['direction'], row['tolerance_pct'], row['target_val']) == ('higher_better', 5.0, 95.0)


def test_weights_that_do_not_total_one_hundred_are_refused_with_the_sum_named(env):
    """The Phase 2 gate item (OD-S3 a). Never rescaled: silently turning 60/60
    into 50/50 moves two people's figures without telling anyone."""
    h = login('heada')
    r = h.put('/api/cps/cpA1', json={'ref': 'A-CP-1', 'title': 'Demo checking point A1',
                                     'mp_id': 'mpA1', 'weight': 60.5})
    assert r.status_code == 400 and r.get_json()['code'] == 'weights_invalid'
    detail = r.get_json()['detail']
    assert 'not 100.5' in detail and 'A-CP-1: 60.5' in detail and 'A-CP-2: 40.0' in detail
    # the stored weights are untouched
    kept = dept_db('demo_a').execute("SELECT weight FROM cps WHERE id='cpA1'").fetchone()
    assert kept['weight'] == 60.0


def test_a_cp_joining_a_weighted_mp_must_say_what_its_share_is(env):
    """Adding a CP under an MP whose weights are already set cannot leave its own
    blank: resolve_weights refuses to half-guess the split (policy 3.4)."""
    h = login('heada')
    r = h.post('/api/cps', json=_cp_payload(mp_id='mpA1'))
    assert r.status_code == 400 and r.get_json()['code'] == 'weights_invalid'
    assert 'needs a weight' in r.get_json()['detail']


# ── imports ────────────────────────────────────────────────────────────────

def test_a_new_cp_from_excel_must_arrive_scoreable(env):
    """The form is not the only way a CP is created (D12). An import that could
    add an unscoreable CP would leave the Phase 2 gate unreachable."""
    import io as _io
    import openpyxl
    def sheet(rows):
        wb = openpyxl.Workbook()
        for r in rows:
            wb.active.append(r)
        buf = _io.BytesIO()
        wb.save(buf)
        return buf.getvalue()
    h = login('heada')
    head = ['Ref', 'Title', 'Direction', 'Target_Val', 'Unit', 'Tolerance_Pct']
    bad = sheet([head[:2], ['A-CP-X', 'no rule']])
    r = h.c.post('/api/cps/import_excel', data={'file': (_io.BytesIO(bad), 'c.xlsx')},
                 headers={'X-CSRF-Token': h.csrf}, content_type='multipart/form-data').get_json()
    assert r['rejected'] == 1 and 'Direction is required' in ' '.join(r['errors'])
    good = sheet([head, ['A-CP-X', 'with a rule', 'lower_better', 3, 'Days', 0]])
    r = h.c.post('/api/cps/import_excel', data={'file': (_io.BytesIO(good), 'c.xlsx')},
                 headers={'X-CSRF-Token': h.csrf}, content_type='multipart/form-data').get_json()
    assert r.get('added') == 1, r
    row = dept_db('demo_a').execute("SELECT direction, tolerance_pct FROM cps WHERE ref='A-CP-X'").fetchone()
    assert (row['direction'], row['tolerance_pct']) == ('lower_better', 0.0)


# ── the formulas are deleted, not merely unused ────────────────────────────

def test_no_entry_path_keeps_a_status_formula_of_its_own():
    """D1/D11: calc_status and parse_target are gone from the codebase, and so is
    the browser's copy of both (the unit-string direction guess and the +/-5 %)."""
    for name in ('app.py', 'services/submission_service.py'):
        src = io.open(os.path.join(ROOT, name), encoding='utf-8').read()
        assert 'def calc_status' not in src and 'def parse_target' not in src, name
        assert 'calc_status(' not in src, name
    page = io.open(os.path.join(ROOT, 'index.html'), encoding='utf-8').read()
    assert 'day|hour' not in page, 'the unit-string direction guess is still in the page'
    assert '* 1.05' not in page and '* 0.95' not in page
    # N3/N4: one save path and one qeUpdateFY
    assert page.count('async function qeSubmit(') == 1
    assert 'qeInlineSave' not in page and 'function qeSave(' not in page
    assert page.count('async function qeUpdateFY(') == 1


# ═══ checkpoint 2d: recompute and the gate ═════════════════════════════════

def _rescore(*args):
    """Run tools/rescore.py against the test data dir, as an operator would."""
    import subprocess
    import sys
    from conftest import DATA
    r = subprocess.run([sys.executable, os.path.join(ROOT, 'tools', 'rescore.py'),
                        '--data-dir', DATA, *args],
                       capture_output=True, text=True, cwd=os.path.join(ROOT, 'tools'))
    return r


def test_the_dry_run_reports_every_change_and_writes_nothing(env):
    """policy §4 item 3: the before/after difference is reported to the owner
    before anything is written. No score silently changes."""
    db = dept_db('demo_a')
    # a result the deleted +/-5 % called compliant: 3.1 days against a 3-day
    # target with tolerance 0 is not compliant under the approved rule
    _perf(db, 'A2', 'A-002', 'cpA2', 'A-CP-2', M1, 3.1, unit='Days', status='C')
    db.commit()
    db.close()
    r = _rescore('--dry-run', '--json')
    assert r.returncode == 0, r.stderr
    rep = json.loads(r.stdout)
    change = rep['departments']['demo_a.db']['changes'][0]
    assert change['from']['status'] == 'C' and change['to']['status'] == 'NC'
    assert change['from']['score_pct'] is None and change['to']['score_pct'] == pytest.approx(96.77)
    # nothing was written
    db = dept_db('demo_a')
    row = db.execute('SELECT status, score_pct FROM perf').fetchone()
    assert (row['status'], row['score_pct']) == ('C', None)
    db.close()


def test_apply_refuses_while_a_live_cp_has_no_tolerance(env):
    """Rescoring then would replace real C/NC verdicts with 'not scored' before
    the rules they are waiting for exist (policy 3.2)."""
    db = dept_db('demo_a')
    _perf(db, 'A2', 'A-002', 'cpA1', 'A-CP-1', M1, 91.2)
    db.execute("UPDATE cps SET tolerance_pct=NULL WHERE id='cpA2'")
    db.commit()
    db.close()
    r = _rescore('--apply', '--yes')
    assert r.returncode == 1
    assert 'tolerance' in r.stderr and 'A-CP-2' in r.stderr
    db = dept_db('demo_a')
    assert db.execute('SELECT score_pct FROM perf').fetchone()['score_pct'] is None
    db.close()


def test_apply_writes_the_figures_behind_a_pinned_backup(env):
    db = dept_db('demo_a')
    _perf(db, 'A2', 'A-002', 'cpA1', 'A-CP-1', M1, 91.2, status='NC')
    db.commit()
    db.close()
    r = _rescore('--apply', '--yes', '--json')
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    assert out['written']['demo_a.db'] == 1 and out['backup'].endswith('pre-rescore')
    db = dept_db('demo_a')
    row = db.execute('SELECT status, achievement_pct, score_pct FROM perf').fetchone()
    assert (row['status'], row['score_pct']) == ('C', 96.0)
    assert row['achievement_pct'] == 96.0
    db.close()
    # the only way back from an irreversible write survives rotation
    from database import backup as backups
    assert 'pre-rescore' in backups.PINNED_KINDS
    assert [b for b in backups.list_backups(env.CFG) if b['kind'] == 'pre-rescore'][0]['pinned']
    # and running it again changes nothing
    again = json.loads(_rescore('--dry-run', '--json').stdout)
    assert again['would_change'] == 0


def test_review_names_every_cp_still_waiting_on_a_decision(env):
    """OD-S6: the owner confirms the direction, target and tolerance of every
    live CP. Zero CPs with an unset tolerance is the Phase 2 gate item."""
    assert _rescore('--review').returncode == 0          # the demo seed is complete
    db = dept_db('demo_a')
    db.execute("UPDATE cps SET tolerance_pct=NULL WHERE id='cpA1'")
    db.commit()
    db.close()
    r = _rescore('--review', '--json')
    assert r.returncode == 3, 'findings a person must look at exit 3 (tools/_cli.py)'
    rep = json.loads(r.stdout)
    assert rep['blocking'] == 1 and rep['ok'] is False
    item = [i for i in rep['departments']['demo_a.db'] if i['ref'] == 'A-CP-1'][0]
    assert 'tolerance_unset' in item['needs'] and item['tolerance_pct'] is None


def _note(db, cp_id, issue, detail):
    """An m0008 finding, as a department migrated from a legacy file carries it.
    The demo seed has none, which is why nothing caught the defect below."""
    db.execute('INSERT INTO migration_report(migration,table_name,row_id,issue,detail,created_at) '
               "VALUES('m0008','cps',?,?,?,'2026-12-31T00:00:00')", (cp_id, issue, detail))


def test_a_tolerance_the_owner_has_set_no_longer_counts_as_unset(env):
    """The m0008 note records what the migration found; `cps` records what is true
    now. Reading `tolerance_unset` from the note as well kept every migrated CP
    flagged after the owner had set its tolerance, so --review never went clean
    and --apply refused for ever, naming CPs whose tolerance was already set:
    the Phase 2 gate could not be closed by any sequence of owner actions.

    Policy 3.2 states the gate item as a fact about the live table - "no CP in
    any live department database has an unset tolerance" - so that is where it
    is read from, and /api/auth/me's banner already agreed.
    """
    db = dept_db('demo_a')
    _perf(db, 'A2', 'A-002', 'cpA1', 'A-CP-1', M1, 91.2, status='NC')
    _note(db, 'cpA1', 'tolerance_unset', 'A-CP-1: set a tolerance before this CP can be scored')
    _note(db, 'cpA1', 'direction_seeded', "A-CP-1: higher_better from unit '%'")
    db.commit()
    assert db.execute("SELECT tolerance_pct FROM cps WHERE id='cpA1'").fetchone()[0] is not None
    db.close()

    r = _rescore('--review', '--json')
    assert r.returncode == 0, r.stdout + r.stderr
    rep = json.loads(r.stdout)
    assert rep['blocking'] == 0 and rep['ok'] is True
    item = [i for i in rep['departments']['demo_a.db'] if i['ref'] == 'A-CP-1'][0]
    # the guessed direction still wants a person; the set tolerance does not
    assert item['needs'] == ['direction_seeded']
    assert item['tolerance_pct'] is not None
    # and the gate can be closed: the figures are written
    assert _rescore('--apply', '--yes').returncode == 0
    db = dept_db('demo_a')
    assert db.execute('SELECT score_pct FROM perf').fetchone()['score_pct'] == 96.0
    db.close()


def test_an_unset_tolerance_still_blocks_once_whatever_the_migration_noted(env):
    """The other direction of the same fix: live state is what blocks, and a note
    beside it neither hides it nor counts it twice."""
    db = dept_db('demo_a')
    db.execute("UPDATE cps SET tolerance_pct=NULL WHERE id='cpA1'")
    _note(db, 'cpA1', 'tolerance_unset', 'A-CP-1: set a tolerance before this CP can be scored')
    db.commit()
    db.close()
    r = _rescore('--review', '--json')
    assert r.returncode == 3
    rep = json.loads(r.stdout)
    assert rep['blocking'] == 1
    item = [i for i in rep['departments']['demo_a.db'] if i['ref'] == 'A-CP-1'][0]
    assert item['needs'].count('tolerance_unset') == 1
    assert _rescore('--apply', '--yes').returncode == 1


def test_the_provisional_banner_states_what_is_outstanding_and_then_clears(env):
    """Step 1.12 hardcoded it to True. The policy is approved, so what is left is
    the per-CP review and the rescore — and the banner goes when they are done."""
    db = dept_db('demo_a')
    _perf(db, 'A2', 'A-002', 'cpA1', 'A-CP-1', M1, 91.2)
    db.execute("UPDATE cps SET tolerance_pct=NULL WHERE id='cpA2'")
    db.commit()
    db.close()
    h = login('heada')
    assert h.get('/api/auth/me').get_json()['provisional']['reason'] == 'tolerance_unset'
    db = dept_db('demo_a')
    db.execute("UPDATE cps SET tolerance_pct=0 WHERE id='cpA2'")
    db.commit()
    db.close()
    # the tolerances are set, but the stored results have not been rescored yet
    assert h.get('/api/auth/me').get_json()['provisional']['reason'] == 'not_rescored'
    assert _rescore('--apply', '--yes').returncode == 0
    assert h.get('/api/auth/me').get_json()['provisional'] is None


def test_the_dry_run_names_the_rows_whose_stored_verdict_it_would_replace(env):
    """OD-S8: nothing marks a status as overridden, so a dept_admin's deliberate
    C/NC/NA and a stale pre-policy status look identical here. The dry run has to
    say so, because the rescore cannot tell them apart and would overwrite both."""
    db = dept_db('demo_a')
    _perf(db, 'A2', 'A-002', 'cpA2', 'A-CP-2', M1, 3.1, unit='Days', status='C')   # -> NC
    _perf(db, 'A3', 'A-003', 'cpA1', 'A-CP-1', M1, 91.2, status='C')               # stays C
    db.commit()
    db.close()
    rep = json.loads(_rescore('--dry-run', '--json').stdout)
    assert rep['overrides_at_risk'] == 1
    at_risk = rep['departments']['demo_a.db']['overrides_at_risk']
    assert [(r['cp_ref'], r['from']['status'], r['to']['status']) for r in at_risk] \
        == [('A-CP-2', 'C', 'NC')]


def test_the_banner_does_not_stay_up_for_a_cp_the_rescore_cannot_fix(env):
    """A result whose CP has an unreadable target can never carry a score, so
    counting it as "not rescored" would leave the banner up for ever."""
    db = dept_db('demo_a')
    _perf(db, 'A2', 'A-002', 'cpA1', 'A-CP-1', M1, 91.2)
    db.execute("UPDATE cps SET target_val=NULL WHERE id='cpA1'")   # m0008 could not parse it
    db.commit()
    db.close()
    assert _rescore('--apply', '--yes').returncode == 0
    me = login('heada').get('/api/auth/me').get_json()
    assert me['provisional'] is None
    # and the CP is still listed for the owner, which is where it belongs
    rep = json.loads(_rescore('--review', '--json').stdout)
    assert 'target_unset' in [n for i in rep['departments']['demo_a.db']
                              if i['ref'] == 'A-CP-1' for n in i['needs']]


# ── OD-S8: a status a person set is recorded, so a rescore keeps it ─────────

def test_an_override_is_recorded_as_one_and_survives_a_rescore(env):
    """Before m0009 nothing distinguished a dept_admin's C/NC/NA from a status
    the old formula left behind, so the rescore overwrote both."""
    h = login('heada')
    entry = {'date': '2026-11-10', 'emp_code': 'A-002', 'cp_ref': 'A-CP-2',
             'total': 10, 'compliant': 10, 'actual_val': 3.1}      # the rule says NC
    assert h.post('/api/perf/quick', json=entry).status_code == 200
    fixed = h.post('/api/perf/quick', json=dict(entry, status_override='C', overwrite=True,
                                                reason='memo arrived late, not their fault')).get_json()
    assert fixed['status'] == 'C' and fixed['status_override'] == 'C'
    # the figure beside it is still the measurement, which is not the override's to move
    assert fixed['score_pct'] == pytest.approx(96.77)
    rep = json.loads(_rescore('--dry-run', '--json').stdout)
    assert rep['overrides_at_risk'] == 0, 'a recorded override is not at risk'
    assert rep['overrides_kept'] == 1
    assert _rescore('--apply', '--yes').returncode == 0
    row = dept_db('demo_a').execute('SELECT status, status_override, score_pct FROM perf').fetchone()
    assert (row['status'], row['status_override']) == ('C', 'C')


def test_a_status_from_before_the_marker_is_reported_not_quietly_replaced(env):
    """A row with no marker predates m0009: its stored verdict cannot be vouched
    for either way, so it is listed for the owner rather than assumed stale."""
    db = dept_db('demo_a')
    _perf(db, 'A2', 'A-002', 'cpA2', 'A-CP-2', M1, 3.1, unit='Days', status='C')
    db.commit()
    db.close()
    rep = json.loads(_rescore('--dry-run', '--json').stdout)
    assert rep['overrides_kept'] == 0 and rep['overrides_at_risk'] == 1


def test_repeat_failures_counts_failures_not_unfiled_months(env):
    """Caught in a browser: the exception panel showed "A-CP-1 x22 repeat
    failures" when 22 of those were months nobody had filed. A CP that keeps
    failing and a CP nobody reports are different problems."""
    db = dept_db('demo_a')
    _perf(db, 'A2', 'A-002', 'cpA2', 'A-CP-2', M1, 9.0, unit='Days')   # NC
    _perf(db, 'A2', 'A-002', 'cpA2', 'A-CP-2', M2, 9.0, unit='Days')   # NC
    db.commit()
    db.close()
    r = login('heada').get(f'/api/perf/exceptions?fy={FY}').get_json()
    assert r['repeat_failures'] == [
        {'cp_ref': 'A-CP-2', 'emp_code': 'A-002', 'emp_name': 'Staff A', 'count': 2}]
    assert r['total_nc'] == 2 and r['total_missing'] > 20


def test_two_people_failing_a_cp_once_each_is_not_a_repeat(env):
    """The tally was keyed on `cp_ref` alone and pooled over the whole department,
    so two people each failing a checking point once were reported as a repeat,
    and one person failing it twice was reported identically. Phase 4 proposes to
    trigger a *required* corrective action off this number
    (`MPCP_IMPROVEMENT_POLICY.md` 3.5), so it has to mean one thing.

    Whether a repeat should mean *consecutive* periods rather than a tally over
    the year is OD-I5, which is open; this fixes only what is wrong either way.
    """
    db = dept_db('demo_a')
    _perf(db, 'A2', 'A-002', 'cpA2', 'A-CP-2', M1, 9.0, unit='Days')   # Staff A,  once
    _perf(db, 'A3', 'A-003', 'cpA2', 'A-CP-2', M2, 9.0, unit='Days')   # Staff A2, once
    db.commit()
    db.close()
    r = login('heada').get(f'/api/perf/exceptions?fy={FY}').get_json()
    assert r['total_nc'] == 2
    assert r['repeat_failures'] == [], 'two people, one failure each, is not a repeat'

    # the same person failing it again is, and only that person is named
    db = dept_db('demo_a')
    _perf(db, 'A3', 'A-003', 'cpA2', 'A-CP-2', f'{FY}/M03', 9.0, unit='Days')
    db.commit()
    db.close()
    r = login('heada').get(f'/api/perf/exceptions?fy={FY}').get_json()
    assert r['repeat_failures'] == [
        {'cp_ref': 'A-CP-2', 'emp_code': 'A-003', 'emp_name': 'Staff A2', 'count': 2}]
