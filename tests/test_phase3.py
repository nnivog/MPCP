"""Phase 3: the result lifecycle.

Every test names the policy clause it holds down. The policy is
MPCP_WORKFLOW_POLICY.md, approved in part 2026-12-30: OD-W1 (a) manager reviews
and head approves, OD-W2 (b) only non-compliant results are reviewed, OD-W3 (b)
a submitted result is scored immediately and approval is a separate flag,
OD-W4 (a) an amendment reopens the result into a new review cycle.
"""
import ast
import datetime
import io
import os

import pytest

from conftest import ROOT, dept_db, login, master_db
from services import calendar_service as cal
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


# ── 3b: the review queue and its transitions ────────────────────────────────

def _nc(db, emp='A2', code='A-002', pkey=M1):
    """A failure to review: A-CP-1 is higher_better, target 95, tolerance 5 %, so
    the bar is 90.25 and 60 is well under it."""
    _perf(db, emp, code, 'cpA1', 'A-CP-1', pkey, 60.0, status='NC')
    db.commit()
    return f'p{emp}cpA1{pkey}'.replace('/', '')


def _lead(db):
    """Make A2 a team lead over A3, which is the case OD-W1 (a) is about and the
    demo tree does not have: two heads and two staff reporting to one of them."""
    db.execute("UPDATE employees SET level=2 WHERE id='A2'")
    db.execute("UPDATE employees SET manager_id='A2' WHERE id='A3'")
    db.commit()


def test_reviewed_by_is_the_exact_inverse_of_reviewers_for(env):
    """If the two disagree in either direction a result sits in a queue nobody
    may act on, or is acted on from a queue it was never shown."""
    db = dept_db('demo_a')
    for _ in range(2):
        emps = [r['id'] for r in db.execute('SELECT id FROM employees')]
        for actor in emps:
            assert wf.reviewed_by(db, actor) == {
                e for e in emps if actor in wf.reviewers_for(db, e)}, actor
        _lead(db)                      # and again over a tree that has a lead in it
    db.close()


def test_the_queue_names_only_the_failures_this_reviewer_may_act_on(env):
    db = dept_db('demo_a')
    pid = _nc(db)                                            # A-002 fails
    _perf(db, 'A3', 'A-003', 'cpA1', 'A-CP-1', M1, 91.2)     # A-003 passes
    db.commit()
    db.close()
    q = login('heada').get('/api/workflow/queue').get_json()
    assert [r['id'] for r in q['waiting_for_me']] == [pid], 'a pass is not reviewed (OD-W2 b)'
    assert q['waiting_for_me'][0]['actions'] == ['take']
    assert q['counts'] == {'waiting': 1, 'my_open': 0, 'under_review': 0, 'sent_back': 0,
                           'oldest_days': q['waiting_for_me'][0]['age_days']}
    assert q['can'] == {'review': True, 'approve': True}
    assert q['my_open'] == []


def test_a_staff_reviewer_sees_their_reports_failures_and_no_one_else_s(env):
    """OD6 shows a staff user only their own results; OD-W1 (a) asks a team lead
    to review their reports'. The queue widens that read to exactly the people
    `reviewed_by` names, which is why it is asserted from both sides."""
    db = dept_db('demo_a')
    _lead(db)
    theirs = _nc(db, 'A3', 'A-003')
    others = _nc(db, 'A1', 'A-001')
    db.close()
    q = login('staffa').get('/api/workflow/queue').get_json()        # staffa is A2
    assert [r['id'] for r in q['waiting_for_me']] == [theirs]
    assert others not in [r['id'] for r in q['waiting_for_me'] + q['my_open']]


def test_a_staff_member_who_reviews_nobody_has_an_empty_queue(env):
    db = dept_db('demo_a')
    _nc(db, 'A3', 'A-003')
    db.close()
    q = login('staffa').get('/api/workflow/queue').get_json()
    assert (q['waiting_for_me'], q['my_open']) == ([], [])
    assert q['can']['review'] is False, 'they hold the capability and review nobody'


def test_a_user_with_no_employee_link_reviews_nothing(env):
    """`perf.review` opens the route; the relationship decides the result, and
    someone who is not in the tree stands in no relationship to anyone."""
    db = dept_db('demo_a')
    _nc(db)
    db.close()
    q = login('moda').get('/api/workflow/queue').get_json()
    assert q['emp_id'] == '' and q['waiting_for_me'] == []


def test_a_colleague_is_refused_over_http_not_only_in_the_service(env):
    db = dept_db('demo_a')
    pid = _nc(db)
    db.close()
    r = login('staffa2').post(f'/api/workflow/{pid}/take')           # staffa2 is A3
    assert r.status_code == 403 and r.get_json()['code'] == 'wf_not_reviewer'


def test_the_route_gate_does_not_decide_which_transition_is_allowed(env):
    """One policy entry opens /api/workflow/<id>/<action> for everyone who files
    results. The capability each transition needs is TRANSITIONS, enforced by
    assert_can, so a staff reviewer may take a result and still not approve it."""
    db = dept_db('demo_a')
    _lead(db)
    pid = _nc(db, 'A3', 'A-003')
    db.close()
    lead = login('staffa')
    assert lead.post(f'/api/workflow/{pid}/take').get_json()['to'] == wf.UNDER_REVIEW
    r = lead.post(f'/api/workflow/{pid}/approve')
    assert r.status_code == 403 and r.get_json()['code'] == 'forbidden_capability'
    assert r.get_json()['details']['capability'] == 'perf.approve'


def test_a_rejection_round_trip_works_end_to_end(env):
    """The 3b gate. Taken, refused for want of a reason, rejected with one, seen
    by the owner, resubmitted, and back in the reviewer's queue."""
    db = dept_db('demo_a')
    pid = _nc(db)
    db.close()
    head, owner = login('heada'), login('staffa')
    assert head.post(f'/api/workflow/{pid}/take').get_json()['to'] == wf.UNDER_REVIEW
    bad = head.post(f'/api/workflow/{pid}/reject', json={'reason': '   '})
    assert bad.status_code == 400 and bad.get_json()['code'] == 'reason_required'
    rec = head.post(f'/api/workflow/{pid}/reject', json={'reason': 'the memo says 70'}).get_json()
    assert (rec['from'], rec['to'], rec['by']) == (wf.UNDER_REVIEW, wf.REJECTED, 'Head A')
    mine = owner.get('/api/workflow/queue').get_json()['my_open']
    assert [r['id'] for r in mine] == [pid] and mine[0]['actions'] == ['submit']
    assert mine[0]['wf_reason'] == 'the memo says 70', 'the owner is told why'
    assert mine[0]['age_days'] == 0, 'how long it has waited is counted from the stamp'
    assert owner.post(f'/api/workflow/{pid}/submit').get_json()['to'] == wf.SUBMITTED
    back = head.get('/api/workflow/queue').get_json()
    assert [r['id'] for r in back['waiting_for_me']] == [pid]
    assert back['waiting_for_me'][0]['wf_state'] == wf.SUBMITTED


def test_every_transition_is_written_to_the_audit_trail(env):
    db = dept_db('demo_a')
    pid = _nc(db)
    db.close()
    head = login('heada')
    head.post(f'/api/workflow/{pid}/take')
    head.post(f'/api/workflow/{pid}/reject', json={'reason': 'figure looks wrong'})
    m = master_db()
    rows = m.execute("SELECT action, target_id, reason, new_value FROM audit_log "
                     "WHERE action LIKE 'WF_%' ORDER BY id").fetchall()
    m.close()
    assert [r['action'] for r in rows] == ['WF_TAKE', 'WF_REJECT']
    assert {r['target_id'] for r in rows} == {pid}
    assert rows[1]['reason'] == 'figure looks wrong'
    assert wf.REJECTED in rows[1]['new_value']


def test_the_queue_follows_the_verdict_in_both_directions(env):
    """The 3b gate: a result that becomes compliant leaves the queue and keeps its
    review history; one that fails again comes back to where it was left."""
    db = dept_db('demo_a')
    pid = _nc(db)
    db.close()
    head = login('heada')
    head.post(f'/api/workflow/{pid}/take')
    d = dept_db('demo_a')
    d.execute("UPDATE cps SET target_val=50.0 WHERE id='cpA1'")     # 60 now clears the bar
    d.commit()
    assert head.get('/api/workflow/queue').get_json()['waiting_for_me'] == []
    row = _row(d, pid)
    assert (row['wf_state'], row['wf_actor']) == (wf.UNDER_REVIEW, 'Head A'), 'history intact'
    d.execute("UPDATE cps SET target_val=95.0 WHERE id='cpA1'")     # and the rule is put back
    d.commit()
    d.close()
    again = head.get('/api/workflow/queue').get_json()['waiting_for_me']
    assert [r['id'] for r in again] == [pid]
    assert again[0]['actions'] == ['approve', 'reject'], 'it resumes where it was left'


def test_a_rewrite_after_approval_sends_the_result_back_for_review(env):
    """How a result that goes wrong again after a sign-off returns: the number
    changed, so 3a resets the state and the queue derives the rest. A change to
    the CP's *rule* alone does not reopen an approval — telling 'changed since
    approval' apart would mean freezing the verdict the policy says never to
    freeze (MPCP_WORKFLOW_POLICY.md 3.3)."""
    head = login('heada')
    entry = {'date': '2026-11-10', 'emp_code': 'A-002', 'cp_ref': 'A-CP-1',
             'total': 10, 'compliant': 6, 'actual_val': 60.0}
    pid = head.post('/api/perf/quick', json=entry).get_json()['id']
    head.post(f'/api/workflow/{pid}/take')
    assert head.post(f'/api/workflow/{pid}/approve').get_json()['to'] == wf.APPROVED
    assert head.get('/api/workflow/queue').get_json()['waiting_for_me'] == []
    r = head.post('/api/perf/quick', json=dict(entry, actual_val=55.0, overwrite=True,
                                               reason='corrected from the memo')).get_json()
    assert (r['id'], r['wf_state']) == (pid, wf.SUBMITTED)
    assert [x['id'] for x in head.get('/api/workflow/queue').get_json()['waiting_for_me']] == [pid]


def test_a_locked_year_refuses_a_transition(env):
    """A transition is a write to `perf` and the lock is respected as it is for
    every other one. A locked year can therefore strand a result mid-review until
    it is unlocked: MPCP_WORKFLOW_POLICY.md OD-W9 puts that to the owner."""
    db = dept_db('demo_a')
    pid = _nc(db)
    db.close()
    adm = login('admin_demo', dept='demo_a')
    assert adm.post(f'/api/cache/{FY}/lock',
                    json={'reason': 'year end', 'locked': True}).get_json()['locked']
    r = login('heada').post(f'/api/workflow/{pid}/take')
    assert r.status_code == 403 and r.get_json()['code'] == 'fy_locked'


# ── 3d: the role-specific dashboard band ────────────────────────────────────

def test_only_an_approver_sees_the_department_backlog(env):
    db = dept_db('demo_a')
    _nc(db)
    db.close()
    assert login('staffa').get('/api/workflow/queue').get_json()['department'] is None


def test_the_department_backlog_counts_this_year_s_unsigned_failures(env):
    """A head's own queue is not this number: a failure nobody picked up sits
    under its team lead and is in no one else's queue. OD-W3 (b) makes this the
    only signal that the review is happening at all."""
    db = dept_db('demo_a')
    _nc(db)                                                             # a failure
    _nc(db, 'A3', 'A-003', M2)                                          # and another
    _nc(db, 'A2', 'A-002', '2082-83/M01')                               # one last year
    _perf(db, 'A2', 'A-002', 'cpA2', 'A-CP-2', M1, 3.0, unit='Days')    # and a pass
    db.commit()
    db.close()
    head = login('heada')
    d = head.get('/api/workflow/queue').get_json()['department']
    assert d['fy'] == FY, 'the latest year, unless one is named'
    assert (d['failures'], d['open'], d['under_review']) == (2, 2, 0)
    assert d['oldest_days'] is None, 'a row with no stamp has no age to report'
    assert head.get('/api/workflow/queue?fy=2082-83').get_json()['department']['open'] == 1


def test_a_signed_off_failure_leaves_the_backlog_but_stays_a_failure(env):
    db = dept_db('demo_a')
    pid = _nc(db)
    db.close()
    head = login('heada')
    head.post(f'/api/workflow/{pid}/take')
    d = head.get('/api/workflow/queue').get_json()['department']
    assert (d['open'], d['under_review'], d['oldest_days']) == (1, 1, 0)
    head.post(f'/api/workflow/{pid}/approve')
    d = head.get('/api/workflow/queue').get_json()['department']
    assert (d['failures'], d['open']) == (1, 0), 'signed off, and still a failure'


# ── 3c: the submission calendar (OD-W5 a) ───────────────────────────────────

WINDOW = datetime.timedelta(days=10)


def _due(key, days=10):
    return (cal.period_end_ad(key) + datetime.timedelta(days=days)).isoformat()


def test_a_deadline_is_counted_from_the_end_of_the_bs_month(env):
    """The two calendars meet here and nowhere else: a BS period ends on a day
    the conversion table decides, and the window is counted in AD days from it."""
    end = cal.month_end_ad(FY, 'Shrawan')
    assert cal.period_end_ad(M1) == end
    assert cal.ad_to_bs(end)['bs_month'] == 'Shrawan', 'the last day is still in the month'
    assert cal.ad_to_bs(end + datetime.timedelta(days=1))['bs_month'] == 'Bhadra'
    assert cal.month_end_ad(FY, 'Ashadh') > cal.month_end_ad(FY, 'Baisakh'), 'the FY wraps'
    for bad in ('July', '', None):
        with pytest.raises(Exception):
            cal.month_end_ad(FY, bad)
    with pytest.raises(Exception):
        cal.period_end_ad(f'{FY}/M13')


def test_the_calendar_names_every_expected_bucket_with_its_due_date(env):
    db = dept_db('demo_a')
    _perf(db, 'A2', 'A-002', 'cpA1', 'A-CP-1', M1, 91.2)
    db.commit()
    db.close()
    j = login('heada').get(f'/api/workflow/calendar?fy={FY}').get_json()
    assert j['window'] == {'submit_days': 10, 'review_days': 10}, 'the approved defaults'
    assert len(j['rows']) == 36, 'three monthly CP assignments, twelve months each'
    first = next(r for r in j['rows'] if r['cp_ref'] == 'A-CP-1' and r['emp_code'] == 'A-002')
    assert (first['due'], first['review_due']) == (_due(M1), _due(M1, 20))
    assert first['state'] == 'filed_undated', 'filed before the lifecycle: no stamp to judge'
    # what is overdue is what is not there, and that is true of every row of history
    today = datetime.date.today().isoformat()
    for r in j['rows']:
        if r['state'] in ('overdue', 'due'):
            assert (r['due'] < today) == (r['state'] == 'overdue'), r


def test_a_result_is_late_or_on_time_against_its_own_window(env):
    db = dept_db('demo_a')
    _perf(db, 'A2', 'A-002', 'cpA1', 'A-CP-1', M1, 91.2)
    _perf(db, 'A2', 'A-002', 'cpA2', 'A-CP-2', M1, 3.0, unit='Days')
    on = cal.period_end_ad(M1) + WINDOW
    db.execute("UPDATE perf SET wf_at=? WHERE cp_id='cpA1'", (on.isoformat() + 'T09:00:00',))
    db.execute("UPDATE perf SET wf_at=? WHERE cp_id='cpA2'",
               ((on + datetime.timedelta(days=1)).isoformat() + 'T09:00:00',))
    db.commit()
    db.close()
    j = login('heada').get(f'/api/workflow/calendar?fy={FY}').get_json()
    rows = {r['cp_ref']: r for r in j['rows']
            if r['bs_month'] == 'Shrawan' and r['emp_code'] == 'A-002'}
    assert (rows['A-CP-1']['state'], rows['A-CP-1']['days']) == ('on_time', 0), 'the last day counts'
    assert (rows['A-CP-2']['state'], rows['A-CP-2']['days']) == ('late', 1)


def test_a_quarterly_cp_is_owed_once_and_is_due_after_its_quarter_ends(env):
    """A deadline attaches to the bucket, not to each month in it: nothing can be
    late before its period is over."""
    db = dept_db('demo_a')
    db.execute("UPDATE cps SET freq='Quarterly' WHERE id='cpA2'")
    _perf(db, 'A2', 'A-002', 'cpA1', 'A-CP-1', M1, 91.2)
    db.commit()
    db.close()
    j = login('heada').get(f'/api/workflow/calendar?fy={FY}').get_json()
    q = [r for r in j['rows'] if r['cp_ref'] == 'A-CP-2']
    assert len(q) == 4 and {r['bucket'] for r in q} == {f'{FY}/Q{i}' for i in (1, 2, 3, 4)}
    assert q[0]['due'] == _due(f'{FY}/M03'), 'the quarter ends with its third month'


def test_changing_the_window_changes_what_is_late_and_rewrites_no_result(env):
    """"Late" is derived every time it is asked, never stored, so widening the
    window cannot silently alter a result."""
    db = dept_db('demo_a')
    _perf(db, 'A2', 'A-002', 'cpA1', 'A-CP-1', M1, 91.2)
    db.execute("UPDATE perf SET wf_at=? WHERE cp_id='cpA1'",
               ((cal.period_end_ad(M1) + datetime.timedelta(days=15)).isoformat() + 'T09:00:00',))
    db.commit()
    before = dict(_row(db, 'pA2cpA1' + M1.replace('/', '')))
    db.close()
    adm = login('heada')
    shrawan = lambda: next(r for r in adm.get(f'/api/workflow/calendar?fy={FY}').get_json()['rows']
                           if r['cp_ref'] == 'A-CP-1' and r['bs_month'] == 'Shrawan')
    assert shrawan()['state'] == 'late'
    assert adm.put('/api/workflow/window', json={'submit_days': 20}).get_json() == {
        'submit_days': 20, 'review_days': 10}
    assert shrawan()['state'] == 'on_time'
    d = dept_db('demo_a')
    assert dict(_row(d, 'pA2cpA1' + M1.replace('/', ''))) == before, 'no result was touched'
    d.close()


def test_the_window_is_validated_and_is_not_a_staff_setting(env):
    adm = login('heada')
    for bad in ({'submit_days': -1}, {'review_days': 400}, {'submit_days': 'soon'},
                {'submit_days': 1.5}):
        r = adm.put('/api/workflow/window', json=bad)
        assert r.status_code == 400 and r.get_json()['code'] == 'bad_request', bad
    r = login('staffa').put('/api/workflow/window', json={'submit_days': 30})
    assert r.status_code == 403 and r.get_json()['code'] == 'forbidden_capability'
    assert adm.get('/api/workflow/window').get_json()['submit_days'] == 10, 'nothing stuck'


def test_the_calendar_shows_a_staff_user_only_their_own_rows(env):
    db = dept_db('demo_a')
    _perf(db, 'A2', 'A-002', 'cpA1', 'A-CP-1', M1, 91.2)
    db.commit()
    db.close()
    j = login('staffa').get(f'/api/workflow/calendar?fy={FY}').get_json()
    assert {r['emp_code'] for r in j['rows']} == {'A-002'}
    assert len(j['rows']) == 24, 'their two CPs, twelve months each'
