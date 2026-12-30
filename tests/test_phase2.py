"""Phase 2 checkpoint 2a: the scoring engine and the structured CP migration.

Every test names the policy clause or defect it holds down. The policy is
MPCP_SCORING_POLICY.md, approved 2026-12-28 (OD-S1 c, OD-S2 a, OD-S3 a, OD-S4 a).
"""
import pytest

from conftest import dept_db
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
