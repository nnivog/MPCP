"""The result lifecycle: the legal transitions and who may make each.

`MPCP_WORKFLOW_POLICY.md`, approved in part 2026-12-30 (OD-W1 a, OD-W2 b,
OD-W3 b, OD-W4 a). This module is to a lifecycle what `scoring_service` is to a
figure: the only place the rules live.

Two things it deliberately does **not** do:

* It never reads or writes `perf.status`. The verdict is the scoring service's
  and the lifecycle is a person's; a result can be compliant and unapproved, or
  approved and non-compliant (policy 1).
* It writes only the `wf_*` columns, never a value. That is why it is the one
  `perf` writer exempt from `assert_not_dataset_fed` (OD-DM7): a result a
  dataset produced is exactly the kind of failure a manager should review, and
  recording that review moves nothing the dataset owns.
* It moves no figure. OD-W3 (b): every submitted result is scored and reported
  exactly as Phase 2 leaves it, and approval records that a named person looked
  at a failure. The owner chose that knowing an approval which changes no
  figure is one people stop giving, so the queue's depth and age are what the
  head's dashboard watches instead.
"""
from services import scoring_service as sc
from services.errors import ApiError

DRAFT, SUBMITTED, UNDER_REVIEW, APPROVED, REJECTED = (
    'draft', 'submitted', 'under_review', 'approved', 'rejected')
STATES = (DRAFT, SUBMITTED, UNDER_REVIEW, APPROVED, REJECTED)

#: a new result is filed, not parked: writing is submitting unless the caller
#: asks for a draft, because OD-W3 (b) scores a submitted result immediately
DEFAULT_STATE = SUBMITTED

SUBMIT, TAKE, APPROVE, REJECT, AMEND = 'submit', 'take', 'approve', 'reject', 'amend'

#: transition -> (states it may be made from, the state it leads to, the
#: capability the route needs, whether a reason is required)
TRANSITIONS = {
    SUBMIT:  ((DRAFT, REJECTED), SUBMITTED, 'perf.submit.own', False),
    TAKE:    ((SUBMITTED,), UNDER_REVIEW, 'perf.review', False),
    APPROVE: ((UNDER_REVIEW,), APPROVED, 'perf.approve', False),
    REJECT:  ((UNDER_REVIEW,), REJECTED, 'perf.review', True),
    AMEND:   ((APPROVED,), SUBMITTED, 'perf.edit', True),
}


def needs_review(row):
    """Only a non-compliant result is reviewed (OD-W2 b).

    Derived from the **current** verdict, never frozen at submission: editing a
    CP's tolerance or running tools/rescore.py can make a filed result
    non-compliant, or stop it being so, long after it was filed. A result that
    becomes compliant leaves the queue with its review history intact.
    """
    return (row['status'] if hasattr(row, 'keys') else row.get('status')) == sc.NC


def reviewers_for(db, emp_id):
    """Employee ids who may review this person's results (OD-W1 a).

    Their manager, from the tree the Org screen already draws. Someone with no
    manager — a department head filing their own results — is reviewed by the
    other heads, because nobody reviews their own work and the alternative is a
    result that can never leave the queue.
    """
    row = db.execute('SELECT manager_id FROM employees WHERE id=?', (emp_id,)).fetchone()
    mgr = row['manager_id'] if row else None
    if mgr:
        return {mgr}
    return approvers_for(db, emp_id)


def approvers_for(db, emp_id):
    """Employee ids who may approve this person's results: the department heads,
    never the person themselves."""
    return {r['id'] for r in db.execute(
        'SELECT id FROM employees WHERE level=1 AND deleted_at IS NULL')} - {emp_id}


def assert_can(db, action, row, actor_emp_id, caps):
    """Raise unless `actor_emp_id` may make this transition on this result.

    Checked in a fixed order so the message names the first real obstacle: the
    transition exists -> the result is in a state it can leave -> it is a result
    this transition applies to -> the actor holds the capability -> the actor is
    the right person.
    """
    if action not in TRANSITIONS:
        raise ApiError('bad_request', f'Unknown transition {action!r}',
                       allowed=sorted(TRANSITIONS))
    froms, to, cap, _reason = TRANSITIONS[action]
    state = row['wf_state'] or DEFAULT_STATE
    if state not in froms:
        raise ApiError('wf_bad_transition',
                       f"A result that is {state.replace('_', ' ')} cannot be "
                       f"{'taken for review' if action == TAKE else action + 'd'}",
                       state=state, action=action, allowed_from=list(froms))
    if action in (TAKE, APPROVE, REJECT) and not needs_review(row):
        raise ApiError('wf_no_review_needed',
                       'Only a non-compliant result goes through review '
                       '(workflow policy 3.3, OD-W2 b)', status=row['status'])
    if cap not in caps:
        raise ApiError('forbidden_capability', f'This needs {cap}', capability=cap)
    owner = row['emp_id']
    if action in (TAKE, REJECT):
        if actor_emp_id not in reviewers_for(db, owner):
            raise ApiError('wf_not_reviewer',
                           "You are not this person's reviewer; their manager is",
                           emp_id=owner)
    elif action == APPROVE:
        if actor_emp_id not in approvers_for(db, owner):
            raise ApiError('wf_not_approver',
                           'Only a department head approves, and nobody approves '
                           'their own result', emp_id=owner)
    elif actor_emp_id and owner and actor_emp_id != owner and 'perf.submit.any' not in caps:
        raise ApiError('not_owner', 'You can only submit your own results')
    return to


def apply(db, action, row, actor_emp_id, actor_name, caps, reason='', now=None):
    """Make the transition. Writes `perf`; the caller holds the transaction and
    writes the audit record, so a refused transition leaves nothing behind."""
    import datetime
    to = assert_can(db, action, row, actor_emp_id, caps)
    if TRANSITIONS[action][3] and not (reason or '').strip():
        raise ApiError('reason_required',
                       f'A reason is required to {action} a result', action=action)
    stamp = now or datetime.datetime.now().isoformat(timespec='seconds')
    db.execute('UPDATE main.perf SET wf_state=?, wf_actor=?, wf_at=?, wf_reason=? WHERE id=?',
               (to, actor_name or '', stamp, (reason or '').strip(), row['id']))
    return {'id': row['id'], 'from': row['wf_state'] or DEFAULT_STATE, 'to': to,
            'action': action, 'by': actor_name or '', 'at': stamp,
            'reason': (reason or '').strip()}


def reviewed_by(db, emp_id):
    """Employee ids whose results this person reviews — the inverse of
    `reviewers_for`, and the only thing the review queue needs to be bounded.

    The two must agree exactly or a result sits in a queue nobody may act on, or
    acts on a queue it was never shown: `tests/test_phase3.py` asserts the
    equivalence over every employee rather than trusting these two queries to
    stay in step.
    """
    if not emp_id:
        return set()
    reports = {r['id'] for r in db.execute(
        'SELECT id FROM employees WHERE manager_id=?', (emp_id,))}
    if db.execute('SELECT 1 FROM employees WHERE id=? AND level=1 AND deleted_at IS NULL',
                  (emp_id,)).fetchone():
        reports |= {r['id'] for r in db.execute(
            "SELECT id FROM employees WHERE manager_id IS NULL OR manager_id=''")}
    return reports - {emp_id}


def may(db, action, row, actor_emp_id, caps):
    """Whether `assert_can` would allow this transition, for listing the actions
    a queue row offers. The question is only ever answered by asking the rule."""
    try:
        assert_can(db, action, row, actor_emp_id, caps)
        return True
    except ApiError:
        return False
