# Phase 3 — Workflow: Implementation Plan

Gate passed in part: `MPCP_WORKFLOW_POLICY.md`, 2026-12-30 — OD-W1 **(a)**, OD-W2 **(b)**,
OD-W3 **(b)**, OD-W4 **(a)**. OD-W5, OD-W6 and OD-W7 stay open and are raised at the checkpoint
that needs each.
Scope from `MPCP_CORRECTION_MASTER_PLAN.md` §3: lifecycle, evidence, amendments to approved
data, the expected-submission calendar, the audit trail, role-specific dashboards.
Exit: **one department completes two monthly cycles in the pilot.**

## What the approved decisions make this

OD-W2 (b) and OD-W3 (b) together mean **the reported figures do not change**. Every submitted
result is scored and counted exactly as Phase 2 leaves it, and the workflow sits beside the
figures rather than in front of them: it is how a *failure* gets investigated and signed off.

That is a much smaller Phase 3 than the master plan's line implies, and it has a direct bearing
on risk — nothing here can move a number that Phase 2 got right. It also means the value of the
whole phase rests on the review queue being used, so the queue's own numbers (how many failures
are waiting, and how long they have waited) are a deliverable, not a nicety.

Phase 3 lands as four checkpoints, each with its own test gate and merge, as Phase 2 did.

## 3a — The lifecycle (the engine and the state)

- A migration adds the lifecycle to `perf`: `wf_state`, and the fields a transition needs —
  who moved it, when, and the reason. Additive only. Existing rows start in the state OD-W7
  chooses; the draft recommends **submitted**, because under OD-W2 (b) only a non-compliant
  result is ever approved and claiming a year of history was reviewed would be a lie the audit
  trail cannot support.
- `services/workflow_service.py`: the legal transitions, who may make each, and nothing else.
  One place, the way `scoring_service` is one place for a figure.
- `submission_service` calls it. Every transition goes through the single write path Phase 1
  built, is audited with its reason through `audit_service`, and is refused when the actor may
  not make it. **No one may approve their own result** — not a decision, a rule.
- `perm.ROLE_CAPS` gains `perf.review` and `perf.approve`. No existing role silently gains
  them; the capability doc is updated in the same change.
- OD-W1 (a) resolves "who" from `employees.manager_id` and level 1 — the same tree `/api/org/tree`
  already walks, so no new master data.

**Gate:** the transition table is tested exhaustively, including every refusal; a result's
verdict and its lifecycle state never touch each other; the full suite stays green and **no
reported figure changes** — asserted, not assumed.

## 3b — The review queue

- `GET /api/workflow/queue`: what is waiting for me, derived from the **current** verdict rather
  than frozen at submission, because a CP's tolerance may change or `tools/rescore.py` may run
  and a result can become non-compliant — or stop being so — after it was filed.
- The transitions as routes: submit, take, approve, reject (reason required), amend.
- The reviewer's screen, and the owner's "sent back to me" list.

**Gate:** a rejection round-trip works end to end; a result that becomes compliant leaves the
queue with its history intact; a result that becomes non-compliant after approval reappears.

## 3c — Evidence and the calendar (needs OD-W5 and OD-W6)

- Evidence on a result, stored under the department's data directory, never in the database and
  never in git, inside the limits the deployment guide already sets, and covered by the backup
  `database/backup.py` already takes.
- The expected-submission calendar: `aggregation_service.expected_periods` already derives
  *what* is owed per frequency. This adds *when*, which is what makes "late" mean anything.

## 3d — Role-specific dashboards and the gate

- Staff: what was sent back to me, and what I still owe this month.
- Reviewer: failures waiting for me, oldest first.
- Head: how many failures are waiting and for how long — the number that matters most under
  OD-W3 (b), because an approval moves no figure and the queue is the only signal that the
  workflow is being used.
- `MPCP_TEST_RESULTS.md` regenerated; the master plan's Phase 3 row closed after two cycles.

## Risks

| Risk | Handling |
|---|---|
| A workflow state and a scoring verdict get conflated | They are separate columns with separate vocabularies, and a test asserts no code path writes one from the other. This is the mistake `perf.status_override` had to be added to undo. |
| Approval becomes a formality because it moves no figure (OD-W3 b) | The queue's age and depth are on the head's dashboard in 3d. The policy records that the owner chose this knowing the trade-off. |
| A wrong *compliant* number is never reviewed (OD-W2 b) | Not fixable inside this decision. The submission rate beside every score and the exception dashboard's "never filed" list are what remain, and both already ship. |
| "Needs review" changes after submission | The queue is computed from the current verdict, never stored. Tested from both directions. |
| Phase 3 disturbs Phase 2's figures | 3a's gate asserts no reported figure changes. OD-W3 (b) means that should be true by construction; the test is there to prove it stayed true. |
