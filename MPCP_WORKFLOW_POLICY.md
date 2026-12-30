# MPCP workflow policy

Status: **APPROVED by the owner on 2026-12-30.** Decisions taken: OD-W1 **(a)** manager reviews /
head approves, OD-W2 **(b)** only non-compliant results are reviewed, OD-W3 **(b)** submitted
results are scored immediately and approval is a separate flag, OD-W4 **(a)** an amendment
reopens the result into a new review cycle, OD-W5 **(a)** a department-wide submission window of
10 days and 10 days, OD-W6 **(a)** evidence optional and never required. OD-W7 shipped as
drafted; OD-W8 and OD-W9 were raised by 3b and ship with the narrow reading of each.

**What those choices make this.** OD-W2 (b) and OD-W3 (b) together mean the workflow is **not a
gate on the figures**: every submitted result is scored and reported exactly as it is today, and
review is how a *failure* gets investigated and signed off. That is a smaller, lighter Phase 3
than the draft assumed, and it is internally consistent. The one consequence worth stating
plainly, because the draft warned about it and the owner chose it anyway: **an approval moves no
figure.** Its value is the record that a named person looked at a failure and said so, and the
reason attached when they did not.

Phase 3 of `MPCP_CORRECTION_MASTER_PLAN.md` is *Draft → Submitted → Under Review → Approved /
Rejected → Resubmitted; evidence; amendments to approved data; expected-submission calendar per
frequency; full audit trail; role-specific dashboards.* That one line is the only description
the project has. Everything else is a business rule, and ground rule 4 says business rules are
not invented in code — they come from a policy the owner approves, exactly as
`MPCP_SCORING_POLICY.md` gated Phase 2.

This document is the Phase 3 gate. §2 states what the code does today, so the decisions are
made against the real system rather than an imagined one. §3 states each rule with its options
and a recommendation. §5 is the decision table.

---

## 1. What a workflow adds that scoring did not

Phase 2 answered *what is this result worth?* Phase 3 answers *is this result finished, and who
says so?* They are separate axes and must not be merged:

| Axis | Column | Values | Decided by |
|---|---|---|---|
| **Verdict** (Phase 2) | `perf.status` | `C`, `NC`, `NA`, `PENDING_POLICY` | the scoring service, from the CP's rule |
| **Lifecycle** (Phase 3) | *does not exist yet* | draft, submitted, under review, approved, rejected | a person, following this policy |

A result can be compliant and unapproved, or approved and non-compliant. Storing both in one
column would recreate exactly the ambiguity that `perf.status_override` had to be added to fix.

## 2. What the code does today

*As it stood at the gate, 2026-12-30. Checkpoints 3a and 3b have since built the lifecycle, the
review queue and its transitions; this table is kept as the record of what the decisions below
were taken against.*

| Rule | Where | Behaviour |
|---|---|---|
| Lifecycle | — | **There is none.** A result is final the moment it is written. |
| Who may write | `submission_service.check_write` | Capability, then the user↔employee link, then CP ownership from effective-dated `cp_assignments`, then the FY lock. Staff may write only their own CPs. |
| Who may change a written result | `mode='replace'` | Needs `perf.edit` (dept_admin, moderator). Audited with old and new values and a **required reason**, in the same transaction. Staff cannot request a change; they can only ask an admin. |
| Freezing a period | `perf_cache.locked` | All or nothing for a whole fiscal year, set by `fy.lock` (master_admin), with a reason shown before anyone types. There is no per-month close. |
| Review | — | None for results. Note the precedent: **imports already have one** — `import_batches` moves `previewed → awaiting_review → committing → committed \| failed`, and sensitive rows need a tick and a reason before the batch commits. |
| Evidence | — | None. A result carries `notes` (free text) and nothing else. Only employee photos can be uploaded. |
| What is expected | `aggregation_service.expected_periods` | Already derives what each CP owes per FY from its frequency: monthly or finer → 12, quarterly → 4, annual → 1. `with_missing` turns the gap into MISSING rows that lower the submission rate. |
| When it is due | — | **Nothing.** A month is filed or not filed; there is no notion of late, and no reminder. |
| Audit | `audit_service.log_audit` | Every write already records actor, action, target, old and new values, reason, IP and request id into `master.audit_log`. A workflow transition is one more action: the trail exists, it has nothing to record yet. |
| Capabilities | `permission_service.ROLE_CAPS` | No review or approve verb exists. The closest is `perf.edit`, which means "may overwrite anything". |
| Dashboards | `index.html` | One dashboard for everyone, filtered by what the role may read. Nothing is role-*specific*. |

**What this means in practice today:** a staff member types a number, and that number is in the
department's reported figure immediately, with no one having looked at it. The only way to
correct it is for a dept_admin to overwrite it.

---

## 3. The policy

### 3.1 The states — **as approved**

```
  draft ──submit──▶ submitted ──▶ (verdict C/NA)  no review needed, counted, done
                        │
                        └──(verdict NC)──▶ under_review ──approve──▶ approved
                                                 │
                                   reject (reason required)
                                                 │
                                                 ▼
                                   owner corrects ──▶ submitted (again)
```

- **draft** — saved but not finished, visible only to its owner and their admins, **in no
  report and not scored**. Optional: a result may be submitted straight away.
- **submitted** — the owner says it is finished. **Scored and reported from this moment**
  (OD-W3 b). If its verdict is C or NA it needs nothing further.
- **under_review** — only a non-compliant result reaches here (OD-W2 b). A reviewer has taken
  it, which stops two reviewers working the same failure.
- **approved** — a named person has looked at the failure and signed it off. The figure does not
  move; the record is the point.
- **rejected** — sent back with a required reason. The owner corrects it and resubmits. If the
  correction makes the result compliant it leaves the queue; if not it returns to review.

*Resubmitted* is not a sixth state: it is a rejected result moving back to **submitted**, and
every cycle is in the audit log.

**A consequence of OD-W2 (b) that the implementation must handle.** "Needs review" is derived
from the verdict, and the verdict can change after submission — when a CP's tolerance or target
is edited, or when `tools/rescore.py --apply` runs. The review queue is therefore computed from
the **current** verdict, never frozen at submission: a result that becomes non-compliant appears
in the queue, and one that becomes compliant leaves it with its review history intact.

**The limit of that, found building 3b and stated here rather than hidden.** A result that is
*rewritten* after approval returns to **submitted** and so comes back to the queue — the number
changed, so the sign-off no longer describes it. A change to the **CP's rule** after an approval
does not reopen it. Telling "this failure is not the one that was signed off" apart from "the
same failure, measured against a rule that has since moved" would mean storing the verdict as it
stood at approval, which is precisely the freezing this section forbids. The audit trail records
both the approval and the CP edit, with their times, so the question is answerable; the queue
does not answer it automatically. If the owner wants a rescore to invalidate existing approvals,
that is a decision to take, and it is not taken here.

### 3.2 Who reviews and who approves — **OD-W1 (this is OD-S5, deferred here)**

- **(a) CHOSEN — the owner's manager reviews; the department head approves.** `employees.manager_id`
  already forms the tree the Org screen draws, and `/api/org/tree` already rolls figures up it.
  No new master data, and it matches how the business already thinks about responsibility.
- **(b) Named reviewer and approver per department.** Two new fields on the department. Simple,
  but one person becomes a bottleneck for everything.
- **(c) Named approver per MP.** Finest grained and closest to real accountability, but it is new
  master data on every MP and someone must keep it current.

Whichever is chosen, two new capabilities appear — `perf.review` and `perf.approve` — and
**nobody may approve their own result**. That last rule is not negotiable and is not a decision.

### 3.3 What must go through review — **OD-W2**

- **(a)** Every result. One rule, nothing to argue about, and the reviewer's queue is exactly
  the month's submissions. At demo scale that is 36 results per department per year.
- **(b) CHOSEN — only non-compliant results.** Much less work. The draft's warning stands and the
  owner accepted it: **a wrong *compliant* number is never caught**, so an unreviewed 100 % is
  worth less than a reviewed 80 %. The mitigation available without changing this decision is
  the submission rate, which every screen already shows beside the score, and the exception
  dashboard, which lists what was never filed.
- **(c) Only amendments to approved data.** Lightest, but then the first version of every number
  is unreviewed, which is the situation today.

### 3.4 What the reports count while a result is unapproved — **OD-W3**

This one touches the approved scoring policy, so it needs care. Policy 3.3 already distinguishes
*scored* from *submitted*, and every screen shows both.

- **(a)** Approved results are scored; submitted-but-unapproved results count as submitted but
  not yet scored. The submission rate rises as soon as work is filed; the score moves only once
  someone has checked it.
- **(b) CHOSEN — everything submitted is scored, approval is a separate flag.** Figures appear as
  soon as work is filed, which is today's behaviour and means **Phase 2's reports do not change
  at all**. The draft's warning stands and the owner accepted it: an approval that changes no
  figure is an approval people stop giving, so the review queue's own numbers — how many
  failures are waiting, and for how long — become the thing to watch, and they belong on the
  head's dashboard (3.8).
- **(c) Nothing counts until approved.** Honest, but a department that is simply slow to review
  looks identical to one that filed nothing, which is the failure mode OD-S2 (a) was chosen to
  avoid.

### 3.5 Amendments to approved data — **OD-W4**

- **(a) CHOSEN — an approved result is reopened by an explicit amendment, which starts a new
  review cycle.** The result returns to **submitted** with its previous approved values kept in the
  audit trail and a required reason. The figure moves only when the amendment is approved.
- **(b) A superseding record.** The original stays and a new row supersedes it. A fuller history,
  but every report and every roll-up must then learn to pick the current one — a change to the
  `UNIQUE(emp_id, cp_id, period_key)` key that Phase 1 built the whole write path around.

### 3.6 When a result is due — **OD-W5**

The expectation side already knows *what* is owed (`expected_periods`). It does not know *when*.
A deadline is needed before "late" means anything, and before any reminder can be sent.

- **(a) CHOSEN — a department-wide submission window: results for a BS month are due N days
  after that month ends, and review M days after that.** Two numbers per department, editable,
  defaulting to **10 and 10**. Simple to explain and to administer, and one place to change it.
- **(b) Per-frequency deadlines** (monthly N days, quarterly M days, annual K days).
- **(c) Per-CP deadlines.** Most accurate, most upkeep, and the owner is already reviewing a
  tolerance for every CP in Phase 2.

A quarterly or annual CP is due the same number of days after **its own** bucket ends, not after
each month: `expected_periods` already says which bucket a result satisfies, so the window is
applied to the bucket rather than invented per frequency. Nothing is called late before its
window closes, and a result filed inside the window is simply on time — "late" is a fact about
the date it was filed, never about its score.

### 3.7 Evidence — **OD-W6**

- **(a) CHOSEN — optional on any result, required on none; a reviewer may reject asking for it.**
  Starts light, costs nothing when unused, and the rejection reason is the lever that already
  exists. Nothing is ever blocked for want of a file.
- **(b) Required for every result.** Thorough and heavy; at 36 results per department per year
  that is 36 files nobody may ever open.
- **(c) Required only where a reviewer asks.** Same as (a) in practice but with a flag; it adds a
  state without adding a rule.

Whatever is chosen, files are stored under the department's data directory (never in the
database, never in git), with the size and type limits the deployment guide already defines for
uploads, and are covered by the backup that `database/backup.py` already takes.

> **Correction, found building 3c-2.** That last clause was not true when it was written:
> `database/backup.py` copied the SQLite files and nothing else, so evidence would have sat
> outside every backup. Making it true was the bulk of the checkpoint — the manifest, the
> staging and the all-or-nothing restore all had to learn about a directory tree. It is true
> now, and `MPCP_DEPLOYMENT_GUIDE.md` says so where an operator will look. The guide also did
> not define upload limits; `MPCP_EVIDENCE_MAX_MB` (10 MB) and an extension whitelist are what
> was built, and both are documented there.

### 3.8 Role-specific dashboards

Not a decision, a consequence: once results have a lifecycle, each role has an obvious first
screen — *my drafts and rejections* for staff, *waiting for me* for a reviewer, *waiting for
approval and this month's progress* for a head. These follow the decisions above and are built
last.

### 3.9 What a reviewer may read — **OD-W8** (raised by 3b)

OD-W1 (a) makes a team lead the reviewer of their reports, and a team lead is often a **staff**
user. OD6 gives a staff connection a view of `perf` holding only their own rows, so without a
widening a lead's review queue would be empty: nobody can review what they cannot see.

3b widened it as narrowly as the decision entails — **the review queue, and only for the exact
employees `reviewed_by` names.** Everywhere else a staff user still sees only their own results:
their reports' months do not appear in their reports, their exports or their dashboards.

- **(a) SHIPPED — the queue only.** The least that OD-W1 (a) requires. A lead sees a report's
  failure when it is waiting on them and not otherwise, so they cannot browse the team's history.
- **(b) A reviewer reads their reports' results everywhere.** Arguably what a manager is, and it
  would make the Team and Reports screens useful to a lead. It is a real change to OD6's read
  scope and must be decided, not assumed.

### 3.10 A locked year and a review in flight — **OD-W9** (raised by 3b)

A transition writes to `perf`, so 3b made it respect `perf_cache.locked` as every other write
does. The consequence: locking a fiscal year can strand a result in **under_review** until the
year is unlocked.

- **(a) SHIPPED — the lock stops transitions.** Consistent with every other write path, and the
  lock is the owner's to lift.
- **(b) The lock stops values, not sign-offs.** Defensible, since a transition moves no figure
  (OD-W3 b), and it means closing a year never strands a review. It makes the lock mean two
  different things depending on which column is written.

---

## 4. What approving this document causes

1. A migration adds the lifecycle state to `perf` (and the amendment and evidence tables the
   decisions above require). Additive only; every existing result is given the state that
   §5 OD-W7 chooses.
2. `submission_service` gains the transitions. Every one goes through the single write path that
   Phase 1 built, is audited with its reason, and is refused when the actor may not make it.
3. `perm.ROLE_CAPS` gains `perf.review` and `perf.approve`; no existing role silently gains them.
4. The scoring and aggregation services learn which states count (3.4). **No scoring rule
   changes** — only which rows reach it.
5. Role-specific dashboards and the reviewer's queue.
6. The Phase 3 gate: one department completes two monthly cycles in the pilot.

## 5. Owner decisions

| ID | Decision | Draft recommendation | Owner's decision |
|---|---|---|---|
| OD-W1 | Who reviews, who approves (3.2) | (a) manager reviews, head approves | **(a) accepted** |
| OD-W2 | What needs review (3.3) | (a) every result | **(b) only non-compliant results** |
| OD-W3 | What unapproved results count for (3.4) | (a) submitted but not scored | **(b) scored immediately; approval is a separate flag** |
| OD-W4 | Amending approved data (3.5) | (a) reopen with a new review cycle | **(a) accepted** |
| OD-W5 | When a result is due (3.6) | (a) a department-wide window | **(a) accepted, defaults 10 and 10** |
| OD-W6 | Evidence (3.7) | (a) optional, a reviewer may demand it | **(a) accepted — optional, never required** |
| OD-W7 | What state existing results start in | **submitted**, not approved: under OD-W2 (b) only a non-compliant result is ever approved, and claiming a year of history was reviewed when nobody reviewed it would be a lie the audit trail cannot support | **Open — needed before the migration in 3a** |
| OD-W8 | What a reviewer may read (3.9) | the review queue only, which is what OD-W1 (a) entails and no more | **Open — raised by 3b, which shipped the narrow reading** |
| OD-W9 | Whether a locked fiscal year stops a review transition (3.10) | **yes**, as it stops every other write to `perf` | **Open — raised by 3b, which shipped the lock** |

Every decision Phase 3 builds on is now taken. OD-W1 to OD-W4 settled the table shape, the
permissions and what the reports count, and 3a, 3b and 3d are built on them; OD-W5 and OD-W6
settle the submission calendar and evidence, which is 3c. OD-W8 and OD-W9 remain open as
*questions about behaviour that already ships*, not as blockers: each can be changed later
without a migration.
