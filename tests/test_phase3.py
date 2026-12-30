"""Phase 3: the result lifecycle.

Every test names the policy clause it holds down. The policy is
MPCP_WORKFLOW_POLICY.md, approved in part 2026-12-30: OD-W1 (a) manager reviews
and head approves, OD-W2 (b) only non-compliant results are reviewed, OD-W3 (b)
a submitted result is scored immediately and approval is a separate flag,
OD-W4 (a) an amendment reopens the result into a new review cycle.
"""
import ast
import io
import os

import pytest

from conftest import ROOT, dept_db, login
from services import scoring_service as sc
from services import workflow_service as wf
from test_phase2 import FY, M1, M2, _perf          # noqa: F401  (same demo fixtures)


def _row(db, pid='p1'):
    return db.execute('SELECT * FROM perf WHERE id=?', (pid,)).fetchone()


def _caps(*extra):
    return {'perf.submit.own', 'perf.edit', *extra}


# ── the two axes never touch (policy 1) ─────────────────────────────────────

def test_the_verdict_and_the_lifecycle_are_separate_columns(env):
    """A result can be compliant and unapproved, or approved and non-compliant.
    Storing both in one column is the ambiguity status_override had to undo."""
    db = dept_db('demo_a')
    cols = {r[1] for r in db.execute('PRAGMA table_info(perf)')}
    assert {'status', 'wf_state'} <= cols
    db.close()
    # only the SQL this module actually runs: its docstring names `perf.status`
    # to say it leaves it alone, which is the opposite of a violation
    src = io.open(os.path.join(ROOT, 'services', 'workflow_service.py'), encoding='utf-8').read()
    sql = [n.args[0].value for n in ast.walk(ast.parse(src))
           if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
           and n.func.attr == 'execute' and n.args and isinstance(n.args[0], ast.Constant)]
    assert sql, 'the module does run SQL; the check below would be vacuous otherwise'
    # It writes only the wf_* columns. That is what lets it skip the dataset
    # guard every other perf writer must pass (OD-DM7): reviewing a failure a
    # dataset produced is exactly what should happen, and no value moves.
    for q in sql:
        for banned in ('status', 'score_pct', 'achievement_pct', 'total', 'compliant',
                       'actual_val', 'target_val', 'notes'):
            assert banned not in q, f'the lifecycle must not touch a value: {q}'


def test_a_new_result_is_submitted_and_counted_at_once(env):
    """OD-W3 (b): writing is submitting, and the figure appears immediately."""
    h = login('heada')
    r = h.post('/api/perf/quick', json={'date': '2026-11-10', 'emp_code': 'A-002',
                                        'cp_ref': 'A-CP-1', 'total': 10, 'compliant': 10,
                                        'actual_val': 91.2}).get_json()
    assert r['wf_state'] == wf.SUBMITTED and r['status'] == 'C'
    fig = h.get(f'/api/analytics/summary?fys={FY}').get_json()['by_cp'][FY]['A-CP-1']
    assert fig['score_pct'] == 96.0, 'an unapproved result still carries its figure'


def test_a_draft_is_saved_without_being_filed(env):
    h = login('heada')
    r = h.post('/api/perf/quick', json={'date': '2026-11-10', 'emp_code': 'A-002',
                                        'cp_ref': 'A-CP-1', 'total': 10, 'compliant': 10,
                                        'actual_val': 91.2, 'draft': True}).get_json()
    assert r['wf_state'] == wf.DRAFT


# ── OD-W2 (b): only a failure is reviewed ───────────────────────────────────

def test_only_a_non_compliant_result_enters_review(env):
    db = dept_db('demo_a')
    _perf(db, 'A2', 'A-002', 'cpA1', 'A-CP-1', M1, 91.2)          # 96 % -> C
    db.execute("UPDATE perf SET wf_state='submitted'")
    db.commit()
    row = _row(db, 'pA2cpA1' + M1.replace('/', ''))
    with pytest.raises(Exception) as e:
        wf.assert_can(db, wf.TAKE, row, 'A1', _caps('perf.review'))
    assert e.value.code == 'wf_no_review_needed'
    db.close()


def test_needs_review_follows_the_current_verdict_not_the_one_at_submission(env):
    """A CP's tolerance can change, or tools/rescore.py can run, long after a
    result was filed. The queue is computed, never frozen."""
    db = dept_db('demo_a')
    _perf(db, 'A2', 'A-002', 'cpA2', 'A-CP-2', M1, 3.0, unit='Days')   # exactly on target -> C
    db.commit()
    from services import aggregation_service as agg
    row = agg.score(agg.load(db, fys=[FY]))[0]
    assert row['status'] == sc.C and not wf.needs_review(row)
    db.execute("UPDATE cps SET target_val=2.0 WHERE id='cpA2'")        # the rule tightened
    db.commit()
    row = agg.score(agg.load(db, fys=[FY]))[0]
    assert row['status'] == sc.NC and wf.needs_review(row)
    db.close()


# ── OD-W1 (a): the manager reviews, the head approves ───────────────────────

def test_the_reviewer_is_the_owner_s_manager(env):
    db = dept_db('demo_a')
    db.execute("UPDATE employees SET manager_id='A1' WHERE id='A2'")
    db.commit()
    assert wf.reviewers_for(db, 'A2') == {'A1'}
    db.close()


def test_someone_with_no_manager_is_reviewed_by_the_other_heads(env):
    """A head files results too, and nobody reviews their own work; the
    alternative is a result that can never leave the queue."""
    db = dept_db('demo_a')
    db.execute("UPDATE employees SET manager_id=NULL WHERE id='A1'")
    db.execute("UPDATE employees SET level=1 WHERE id='A2'")
    db.commit()
    assert wf.reviewers_for(db, 'A1') == {'A2'}
    assert 'A1' not in wf.approvers_for(db, 'A1'), 'nobody approves their own result'
    db.close()


def test_a_colleague_cannot_review_and_the_owner_cannot_approve(env):
    db = dept_db('demo_a')
    _perf(db, 'A2', 'A-002', 'cpA2', 'A-CP-2', M1, 9.0, unit='Days', status='NC')
    db.execute("UPDATE employees SET manager_id='A1' WHERE id='A2'")
    db.execute("UPDATE perf SET wf_state='submitted', status='NC'")
    db.commit()
    row = _row(db, 'pA2cpA2' + M1.replace('/', ''))
    with pytest.raises(Exception) as e:
        wf.assert_can(db, wf.TAKE, row, 'A3', _caps('perf.review'))    # a colleague
    assert e.value.code == 'wf_not_reviewer'
    db.execute("UPDATE perf SET wf_state='under_review'")
    db.commit()
    row = _row(db, 'pA2cpA2' + M1.replace('/', ''))
    with pytest.raises(Exception) as e:
        wf.assert_can(db, wf.APPROVE, row, 'A2', _caps('perf.approve'))  # their own
    assert e.value.code == 'wf_not_approver'
    db.close()


# ── the transition table ────────────────────────────────────────────────────

def test_every_transition_refuses_a_state_it_cannot_leave(env):
    db = dept_db('demo_a')
    _perf(db, 'A2', 'A-002', 'cpA2', 'A-CP-2', M1, 9.0, unit='Days', status='NC')
    db.execute("UPDATE employees SET manager_id='A1' WHERE id='A2'")
    db.commit()
    pid = 'pA2cpA2' + M1.replace('/', '')
    caps = _caps('perf.review', 'perf.approve')
    legal = {(s, a) for a, (froms, _to, _c, _r) in wf.TRANSITIONS.items() for s in froms}
    for state in wf.STATES:
        db.execute('UPDATE perf SET wf_state=? WHERE id=?', (state, pid))
        db.commit()
        row = _row(db, pid)
        for action in wf.TRANSITIONS:
            actor = 'A1' if action in (wf.TAKE, wf.APPROVE, wf.REJECT) else 'A2'
            if (state, action) in legal:
                assert wf.assert_can(db, action, row, actor, caps) == wf.TRANSITIONS[action][1]
            else:
                with pytest.raises(Exception) as e:
                    wf.assert_can(db, action, row, actor, caps)
                assert e.value.code == 'wf_bad_transition', (state, action)
    db.close()


def test_a_rejection_needs_a_reason_and_an_amendment_reopens_the_cycle(env):
    """OD-W4 (a): an approved result is reopened by an explicit amendment."""
    db = dept_db('demo_a')
    _perf(db, 'A2', 'A-002', 'cpA2', 'A-CP-2', M1, 9.0, unit='Days', status='NC')
    db.execute("UPDATE employees SET manager_id='A1' WHERE id='A2'")
    db.execute("UPDATE perf SET wf_state='under_review'")
    db.commit()
    pid = 'pA2cpA2' + M1.replace('/', '')
    caps = _caps('perf.review', 'perf.approve')
    with pytest.raises(Exception) as e:
        wf.apply(db, wf.REJECT, _row(db, pid), 'A1', 'heada', caps, reason='  ')
    assert e.value.code == 'reason_required'
    out = wf.apply(db, wf.REJECT, _row(db, pid), 'A1', 'heada', caps, reason='figure looks wrong')
    assert (out['from'], out['to'], out['reason']) == ('under_review', 'rejected', 'figure looks wrong')
    # the owner corrects it and it goes back for review
    assert wf.apply(db, wf.SUBMIT, _row(db, pid), 'A2', 'staffa', caps)['to'] == 'submitted'
    db.execute("UPDATE perf SET wf_state='approved'")
    db.commit()
    with pytest.raises(Exception) as e:
        wf.apply(db, wf.AMEND, _row(db, pid), 'A2', 'staffa', caps, reason='')
    assert e.value.code == 'reason_required'
    assert wf.apply(db, wf.AMEND, _row(db, pid), 'A2', 'staffa', caps,
                    reason='corrected memo date')['to'] == 'submitted'
    db.close()


def test_rewriting_a_result_stales_its_sign_off(env):
    """The number changed, so a prior approval no longer describes it."""
    db = dept_db('demo_a')
    _perf(db, 'A2', 'A-002', 'cpA1', 'A-CP-1', M1, 91.2)
    db.execute("UPDATE perf SET wf_state='approved'")
    db.commit()
    db.close()
    h = login('heada')
    r = h.post('/api/perf/quick', json={'date': '2026-11-10', 'emp_code': 'A-002',
                                        'cp_ref': 'A-CP-1', 'total': 5, 'compliant': 5,
                                        'actual_val': 60.0, 'overwrite': True,
                                        'reason': 'wrong month'}).get_json()
    assert r['wf_state'] == wf.SUBMITTED


# ── the migration (OD-W7 as drafted) ────────────────────────────────────────

def test_results_that_predate_the_workflow_are_submitted_not_approved(env):
    """Claiming a year of history was reviewed would be a lie the audit trail
    cannot support; `submitted` is exactly true."""
    db = dept_db('demo_a')
    db.execute("INSERT INTO perf(id,fy,bs_month,quarter,emp_id,emp_code,cp_id,cp_ref,period_key,status) "
               "VALUES('old',?,'Shrawan','Q1','A2','A-002','cpA1','A-CP-1',?,'C')", (FY, M1))
    db.execute("UPDATE perf SET wf_state=NULL WHERE id='old'")
    db.commit()
    from database.migrations import m0010_workflow as mig
    mig.department(db, {})
    assert _row(db, 'old')['wf_state'] == 'submitted'
    db.close()


def test_no_reported_figure_changes(env):
    """3a's gate. OD-W3 (b) means this is true by construction; the test is here
    so it stays true."""
    db = dept_db('demo_a')
    _perf(db, 'A2', 'A-002', 'cpA1', 'A-CP-1', M1, 91.2)
    _perf(db, 'A3', 'A-003', 'cpA1', 'A-CP-1', M2, 76.0)
    db.commit()
    db.close()
    h = login('heada')
    before = h.get(f'/api/analytics/summary?fys={FY}').get_json()
    d = dept_db('demo_a')
    for state in wf.STATES:
        d.execute('UPDATE perf SET wf_state=?', (state,))
        d.commit()
        assert h.get(f'/api/analytics/summary?fys={FY}').get_json() == before, state
    d.close()
