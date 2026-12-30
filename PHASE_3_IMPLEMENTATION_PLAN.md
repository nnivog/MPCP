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

## 3a — The lifecycle (done)

- `m0010_workflow`: `perf.wf_state`, `wf_actor`, `wf_at`, `wf_reason`. Additive only. Existing
  rows become **submitted** (OD-W7 as drafted): under OD-W2 (b) only a non-compliant result is
  ever approved, so marking a year of history `approved` would claim a review that never
  happened. `submitted` is exactly true — the work was filed and counted, and nobody has signed
  off the failures.
- `services/workflow_service.py`: the states, the legal transitions, and who may make each.
  One place, the way `scoring_service` is one place for a figure. It runs no SQL that touches
  `status`, `score_pct` or `achievement_pct`, and a test reads its AST to keep it that way.
- `needs_review()` is derived from the **current** verdict, never stored: editing a CP's
  tolerance or running `tools/rescore.py` can make a filed result non-compliant, or stop it
  being so, long after it was filed.
- `reviewers_for()` / `approvers_for()` resolve OD-W1 (a) from `employees.manager_id` and
  level 1 — the tree `/api/org/tree` already walks, so no new master data. Someone with no
  manager is reviewed by the other heads, because **nobody reviews their own work** and the
  alternative is a result that can never leave the queue.
- `submission_service` sets the state on every write, and **any write resets it to submitted**:
  the number changed, so a prior sign-off is stale, which is also how OD-W4 (a) falls out. A
  caller that is not finished passes `draft: true`.
- `perm.ROLE_CAPS` gains `perf.review` (staff, dept_head, dept_admin) and `perf.approve`
  (dept_head, dept_admin). The capability opens the route; the relationship decides the result.
  `docs/capabilities.md` and `docs/errors.md` updated in the same change.

**Gate: passed.** The transition table is tested exhaustively from every state, including every
refusal; the verdict and the lifecycle never touch; and **no reported figure changes** — the
summary endpoint is asserted byte-identical across all five lifecycle states.

## 3b — The review queue (done)

- `GET /api/workflow/queue`: what is waiting for me, derived from the **current** verdict rather
  than frozen at submission, because a CP's tolerance may change or `tools/rescore.py` may run
  and a result can become non-compliant — or stop being so — after it was filed. A row is in the
  queue when this actor may actually make a transition on it, which is asked of
  `workflow_service.assert_can` rather than re-derived, so the queue and the routes cannot drift.
- `POST /api/workflow/<id>/<action>`: the five transitions, each audited as `WF_<ACTION>` with
  its reason, in one transaction with the write.
- `aggregation_service.load` carries the lifecycle columns and filters on state, so the queue
  scores and lists in one pass. The reviewer's rows are read from `main.perf` for exactly the
  employees `reviewed_by` names: OD6 hides a staff lead's reports from them, and nobody can
  review what they cannot see. Raised as **OD-W8**; the narrow reading shipped.
- The Review tab: failures waiting on you with the queue's depth and age, and *yours to act on* —
  what was sent back, and drafts, which nothing else surfaced. The buttons on a row are the
  server's `actions`, so one that appears is one that works.
- A transition respects the FY lock as every other write to `perf` does, which can strand a
  result mid-review in a locked year. Raised as **OD-W9**; the lock shipped.

**Gate: passed.** The rejection round-trip is tested end to end over HTTP; a result that becomes
compliant leaves the queue and keeps its review history, and resumes where it was left when it
fails again; a result rewritten after approval returns to the queue. `reviewed_by` is asserted to
be the exact inverse of `reviewers_for` over every employee, because a disagreement either way
means a result nobody can act on. The one limit found and recorded rather than papered over: a
change to a CP's **rule** does not reopen an existing approval — see
`MPCP_WORKFLOW_POLICY.md` 3.1.

## 3c-1 — The submission calendar (done)

OD-W5 **(a)**, decided 2026-12-30: a department-wide window, defaulting to **10 days** to submit
and **10 days** to review.

- `m0011_submission_window`: one typed row per department holding the two numbers. A key/value
  settings table would take any future setting without a migration, which is what ground rule 3
  asks us not to have.
- `calendar_service.month_end_ad` / `period_end_ad`: the one place the two calendars meet. A
  deadline is counted in AD days from the end of a **BS** period, whose length comes from the
  pinned conversion table — Shrawan is not July and the lengths differ year to year.
- `aggregation_service.schedule`: every expected **bucket** with the result that satisfies it.
  `with_missing` answers *was it filed?*; this answers *which window was it due in?*, which
  differs only because a quarterly CP is owed once for three months. The anchor is the bucket's
  **last** owed month: nothing can be late before its period is over.
- `GET /api/workflow/calendar`, and `GET`/`PUT /api/workflow/window` for the two numbers
  (`fy.manage`, audited as `WF_WINDOW`).
- The Review tab gained *what is owed*, and the dashboard band's owner card now reads **overdue**
  — the actionable half of "never filed" — with the whole-year count beside it so the two are
  plainly the same thing measured at two moments.

**Late is derived, never stored.** Widening the window changes what is late and rewrites no
result; a test asserts the row is byte-identical afterwards. A result filed **before** the
lifecycle existed carries no filing stamp, so it comes back as `filed_undated` rather than as a
guess — what is *overdue*, by contrast, is derivable for every row of history, because it is
precisely what is not there.

**Gate: passed.** Seven tests over the BS month-end conversion, the bucket anchoring for a
quarterly CP, on-time versus late on the day itself, the window's validation and capability, and
a staff user seeing only their own 24 buckets. Checked in a browser as an admin (36 buckets: 11
overdue, 21 not yet due, 4 filed undated) and as staff (24: 7 overdue, 14 not yet due, 3 undated).

## 3c-2 — Evidence (done)

OD-W6 **(a)**, decided 2026-12-30: optional on any result, required on none; a reviewer who
wants evidence sends the result back asking for it. Nothing here blocks a write.

- `m0012_evidence`: the row records what was uploaded, where it is and what it hashed to. The
  file never goes in the database. A delete is soft — that a file was attached and then removed
  is part of the record even when the bytes are gone.
- `services/evidence_service.py` holds the three rules that would be dangerous in two copies:
  **the file is never stored under the name a person gave it** (a path built from untrusted text
  is a path that can traverse), **the extension is a whitelist and the bytes are always served as
  an attachment with `nosniff`** (an uploaded `.svg` rendered inline is a scripting hole in an
  internal tool), and **nothing is written to the database until the bytes are on disk and
  hashed** (a row pointing at a file that is not there is worse than no row).
- Routes on the result and on the file; the Review tab's rows carry a paperclip with a count,
  and the modal is where an owner attaches the memo a reviewer asked for — the same screen they
  resubmit from, which is the whole point of OD-W6 (a).
- **The backup had to learn about a directory.** `database/backup.py` copied the SQLite files and
  nothing else, so the policy's "covered by the backup" was not true. It now archives the tree as
  `evidence.zip` with its own checksum in the manifest, stages it by extracting beside the live
  tree, and swaps it in with the same reversible rename that moves a database into place. A
  backup that carries **no** archive predates the feature and leaves the live tree alone: it
  cannot speak about evidence, and deleting files it never saw would be the opposite of a
  restore.

**Gate: passed.** Twelve tests, most of them about the backup rather than the feature: the
archive is checksummed and a corrupted one is caught; a restore puts the tree back and takes away
what was attached after it; a pre-evidence backup leaves the tree alone; an archive entry that
escapes its directory rejects the whole restore, because a staged restore is uploaded and so the
archive is untrusted input. Refused uploads — wrong kind, too large, empty — leave no bytes
behind, and a locked year refuses an attachment while never refusing a read.

## 3d — Role-specific dashboards (done)

**One band, not three dashboards.** Each card appears when it applies to the person looking, so
a staff member sees three and a department head four, and there is one code path rather than one
per role. It sits above the dashboard's own content, which now re-renders beneath it rather than
replacing it — the provisional banner survives a layout render for the same reason.

- **Staff** — what was sent back to you (and what you left in draft), and how many results you
  were expected to file this year and never did. It is labelled *never filed*, not *late*:
  what makes a submission late is **OD-W5**, which is open, and counting a month nobody filed is
  a fact where calling it late would be a rule nobody has approved.
- **Reviewer** — failures waiting on you and the age of the oldest; the Review tab lists them
  oldest first. `can.review` is the **relationship**, not the capability: staff hold
  `perf.review` because a team lead is often a staff user, so someone who manages nobody is told
  that rather than shown an empty queue for ever.
- **Head** — the department's open failures for the FY, out of its total, with the oldest age.
  A head's own queue is not that number: a failure nobody picked up sits at `submitted` under
  its team lead and is in no one else's queue. Under OD-W3 (b) an approval moves no figure, so
  this is the only signal that the review is happening at all. Bounded to one FY, because
  deriving it scores every row of that year.
- `tools/browser_check.py --user` signs in as any demo user and visits the screens that user may
  open, which is how the **staff** view of a screen gets looked at for the first time.
- `MPCP_TEST_RESULTS.md` regenerated.

**Gate: passed.** The department figure is refused to anyone without `perf.approve`, counts only
non-compliant results, excludes the ones already signed off while still counting them as
failures, and honours the FY asked for. Checked in a browser as a department admin (13 screens)
and as a staff user (5 screens).

The master plan's Phase 3 row closes when one department completes **two monthly cycles in the
pilot** — that is the owner's, not the code's, and 3c is still ahead of it.

## Risks

| Risk | Handling |
|---|---|
| A workflow state and a scoring verdict get conflated | They are separate columns with separate vocabularies, and a test asserts no code path writes one from the other. This is the mistake `perf.status_override` had to be added to undo. |
| Approval becomes a formality because it moves no figure (OD-W3 b) | The queue's age and depth are on the head's dashboard in 3d. The policy records that the owner chose this knowing the trade-off. |
| A wrong *compliant* number is never reviewed (OD-W2 b) | Not fixable inside this decision. The submission rate beside every score and the exception dashboard's "never filed" list are what remain, and both already ship. |
| "Needs review" changes after submission | The queue is computed from the current verdict, never stored. Tested from both directions. |
| Phase 3 disturbs Phase 2's figures | 3a's gate asserts no reported figure changes. OD-W3 (b) means that should be true by construction; the test is there to prove it stayed true. |
