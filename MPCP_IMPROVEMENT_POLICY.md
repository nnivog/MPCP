# MPCP improvement policy

Status: **DRAFT — awaiting owner decisions.** Written 2026-12-31, after Phase 3's code was
complete and **before the pilot has run a single cycle.**

That last clause is the most important sentence in this document. Phase 2's policy was written
against a year of real results, and Phase 3's against a working review path. This one is written
against nothing: nobody has yet reviewed a failure in MPCP, so nobody knows how many failures a
month produces, how many of them repeat, or how long a sign-off actually waits. Several decisions
below ask for a number — how many failures make a repeat, how many periods prove an action
worked — and those numbers should come from the pilot, not from this draft. §6 lists exactly
which figures the pilot produces and which decision each one settles.

So this is a gate document in the same shape as `MPCP_SCORING_POLICY.md` and
`MPCP_WORKFLOW_POLICY.md`, and it is deliberately **not** ready to approve. It exists so the
questions are written down, with their options and their costs, while the system is fresh —
and so the pilot can be run as the experiment that answers them rather than as a demo.

Phase 4 of `MPCP_CORRECTION_MASTER_PLAN.md` is *CAPA module with verification of effectiveness;
repeat-deviation detection and escalation; management dashboard; production hardening (WSGI
server, pinned deps)*, with defect note N8. As with Phase 3, that one line is the only
description the project has, and everything else is a business rule that ground rule 4 keeps
out of code until the owner decides it.

§2 states what the code does today, so the decisions are made against the real system. §3 states
each rule with its options and a recommendation. §5 is the decision table. §6 is the pilot.

---

## 1. What an improvement loop adds that review did not

Phase 2 answered *what is this result worth?* Phase 3 answered *is it finished, and who says so?*
Phase 4 answers the question neither touches: **did anything change because of it?**

Under the approved workflow policy the honest summary of today is narrow and was chosen
knowingly. OD-W2 (b) sends only non-compliant results to review. OD-W3 (b) means an approval
moves no figure. So the whole of Phase 3 produces exactly one durable thing per failure: a
record that a named person looked at it, and a reason if they sent it back. Nothing in the system
asks what will be done, who will do it, by when, or whether it worked.

That is the gap. A failure that is signed off and repeats next month is, as far as MPCP is
concerned, two unrelated sign-offs.

| Axis | Column | Decided by |
|---|---|---|
| **Verdict** (Phase 2) | `perf.status` | the scoring service, from the CP's rule |
| **Lifecycle** (Phase 3) | `perf.wf_state` | a person, following the workflow policy |
| **Action** (Phase 4) | *does not exist* | a person, following this policy |

The same warning as the workflow policy's §1 applies with the same force: these are three axes
and must stay in three places. A CAPA is not a sixth workflow state.

## 2. What the code does today

| Rule | Where | Behaviour |
|---|---|---|
| A reason for a failure | `perf.wf_reason` | One free-text field, written when a reviewer rejects. It is the reason *for sending it back*, not a root cause, and nothing reads it but the queue. |
| An action, an owner, a due date | — | **None of the three exists.** |
| Verification that an action worked | — | None. |
| Repeat detection | `/api/perf/exceptions` | Counts non-compliant months per `cp_ref` **and employee** within the selected fiscal year, returning any count above 1. Still a yearly tally, not a run of consecutive periods — that is OD-I5. |
| Escalation | — | None. No notification path of any kind exists: no mail, no in-app notice. The review queue and the head's dashboard band are pull-only. |
| Management dashboard | `index.html`, `_dept_backlog` | 3d's work band shows a head how many failures are open, how many are under review and the age of the oldest. It reports the *queue*, not the *actions*, because there are no actions. |
| The audit trail | `master.audit_log` + the 3-series viewer | Every transition, every edit, every reason, filterable and paged. A CAPA is more rows in it; the trail is ready and has nothing to record. |
| Production serving | `app.py` `serve()` | ~~`app.run(debug=False, threaded=True)`~~ **waitress**, one process, `MPCP_THREADS` threads, no fall back (N8 closed 2026-12-31). |
| One process only | `CFG.APP_LOCK` | Startup takes an exclusive lock and a second MPCP refuses to start. `_daily_backup_loop` is correct *because* of that lock. |
| Journal mode | `database/runner.py` | The runner asserts no database is in WAL mode: the Phase 1 cross-file transaction depends on the rollback journal. |
| Dependency pinning | `requirements.lock` | **Every** package pinned, direct and transitive, with the SHA-256 of every published distribution; Docker and CI install with `--require-hashes` (N8 closed 2026-12-31). |
| Deployment documentation | `MPCP_DEPLOYMENT_GUIDE.md` | Gained a **Serving it in production** section on 2026-12-31: the WSGI server, why one process, `MPCP_THREADS`, the reverse proxy that owns TLS, and the hashed lock. |

> **A defect, not a decision — fixed 2026-12-31.** `repeat_failures` was keyed on `cp_ref` alone
> and aggregated over the whole department, so two different people each failing the same
> checking point once were reported as a repeat, and one person failing it twice was reported
> identically. It is now keyed on the checking point **and** the employee, and the screen names
> who. Two regression tests reproduce the pooling first. Whether a repeat should mean a run of
> *consecutive* periods rather than a tally over the year is §3.5 / OD-I5 and is still open —
> this fixed only what was wrong whichever way that goes.

---

## 3. The policy

### 3.1 What a corrective action hangs off — **OD-I1**

- **(a) One result.** Finest grained, and the cheapest to build: the review queue already has the
  row in hand and already collects a reason on rejection. But a checking point that fails for six
  months produces six action plans describing the same problem, and nobody writes the sixth.
- **(b) RECOMMENDED — the checking point and the employee together, with the failing periods
  listed on it.** One record per recurring problem, which is what an improvement action actually
  addresses. It needs its own opened and closed dates, because "this CP keeps failing" has no
  natural end, and it needs the periods attached so the record says *which* failures it covers.
- **(c) Free-standing, linked to any number of results.** Most general and closest to a real
  quality system, but nothing forces a link, and an action linked to nothing is a note.

**The cost of (b), stated plainly.** The sign-off and the action would then live at different
grains: Phase 3 approves a *result*, Phase 4 would act on a *CP and a person*. A reviewer
approving November's failure must be shown the open action that already covers it, or they will
open a second one. That is a screen requirement, not an afterthought.

### 3.2 What a corrective-action record holds — **OD-I2**

- **(a) One free-text field.** Cheapest, and indistinguishable from the `wf_reason` that already
  exists. Nothing can be counted, sorted or chased.
- **(b) RECOMMENDED — root cause, action, owner, due date, state.** Five fields, and the minimum
  that makes *"three actions are overdue"* a number a dashboard can show. Two constraints matter:
  the **owner is an employee id**, not a name, so it joins the tree OD-W1 (a) already uses; and
  the **due date is an AD date**, because a BS month cannot be compared to today without the
  calendar service, and a due date is checked on every page load.
- **(c) A structured method — 8D, five-whys or fishbone categories.** Right for a manufacturing
  QMS; heavy for a department filing 36 results a year.

### 3.3 When an action is required — **OD-I3**

This decision has exactly the shape of OD-W2, and the same two failure modes sit at its ends.

- **(a) On every rejected result.** Natural — a rejection already demands a reason — but a
  rejection is often "you typed the wrong number", which needs a correction, not an action plan.
- **(b) On every approved non-compliant result.** The sign-off must say what will be done. This
  gives the approval the consequence that OD-W3 (b) took away from it, which is a real argument.
  It is also the volume that OD-W2 (b) was chosen to avoid, one layer down.
- **(c) RECOMMENDED — only on a repeat deviation (§3.5).** The first failure gets a reason; a
  failure that repeats gets a plan. It matches what a department can actually sustain, and the
  trigger is computable rather than remembered.
- **(d) Never required, always available.** The lesson of OD-W3 (b), which the owner accepted and
  which this document should not repeat twice: a step with no consequence is a step people stop
  taking.

**This is the decision the pilot should settle, not this draft.** (c) is recommended on the
assumption that repeats are a minority of failures. If the pilot's first two cycles show that
most failures repeat, (c) is (b) with extra machinery and (b) is the honest choice.

### 3.4 Verification of effectiveness — **OD-I4**

The master plan names this explicitly, and it is the part of a CAPA that systems usually skip.

- **(a) Derived.** The action is effective if the same checking point is compliant for the next
  N periods. The scoring service already produces every figure this needs, so it costs nothing
  per action and cannot be gamed.
- **(b) Stated by a person**, with a required note, after the due date. Captures judgement that
  numbers miss — a figure can recover for reasons unrelated to the action.
- **(c) RECOMMENDED — both, in two columns.** The derived result is free and is shown; a person
  closes the record and says why. Each catches what the other misses.

**Two constraints that (c) makes unavoidable, and that (a) and (b) hide.** First, *closed* and
*verified* are different columns, not one state: an action can be completed in a week and cannot
be verified for N periods, so a single status field would have to lie about one of them. Second,
N is counted in the **CP's own buckets** — three quarters for a quarterly CP, not three months —
which means it goes through `aggregation_service.expected_periods`, the same function the
submission calendar already uses. N defaults to 3 and should be confirmed by the pilot.

### 3.5 What counts as a repeat deviation — **OD-I5**

- **(a) N failures of the same CP in a fiscal year.** What the code does today, with N = 2 — and,
  as §2 records, department-wide rather than per person, which is a defect either way.
- **(b) RECOMMENDED — N consecutive failed periods for the same CP **and** the same employee**,
  N defaulting to 2 and stored beside the submission window in `dept_settings`, where a department
  can already set its own numbers. *Consecutive* is what makes it a pattern rather than a tally:
  two failures in Shrawan and Jestha are not the same fact as two in a row. "Consecutive" is read
  from the expected buckets, so a month nobody filed breaks a run rather than silently continuing it.
- **(c) A failure after an action was closed on the same CP and person — a relapse.**

(b) and (c) are not alternatives and the recommendation is to build both, because they are
different facts and deserve different loudness: (b) says nobody has acted yet, (c) says someone
acted and it did not hold. (c) is also the natural partner of OD-I4's verification — a relapse
*is* a failed verification, arriving from the other direction.

### 3.6 Escalation — **OD-I6**

Escalation *to whom* is not a new question: OD-W1 (a) already made the manager tree the review
tree, so a repeat escalates to the reviewer's own manager, and a department's escalation stops at
its head. What is open is **how they hear about it.**

- **(a) RECOMMENDED first — on screen only.** The head's work band (3d) gains repeats and overdue
  actions beside the review backlog it already shows. No new infrastructure, no new failure mode,
  and it works the day it ships. It requires someone to look, which is the whole of its weakness.
- **(b) In-app notifications.** `TODOS.md` already carries a notification item for refresh
  failures and items needing review, so this would land in one place rather than two. A real
  build: a table, a read state, and a decision about what clears a notice.
- **(c) Email.** What people actually read. It is also the first outbound network dependency MPCP
  would have, with SMTP credentials to keep out of git and logs under ground rule 8, a queue for
  when the server is unreachable, and a new way for the application to be the reason a result was
  not filed. Worth doing, and worth doing after a cycle has proved the content is right — nothing
  teaches people to ignore mail faster than a wrong alert.

### 3.7 The management dashboard

Not a decision, a consequence. Once actions exist with owners and dates, the head's screen gains
four figures it cannot show today: open actions, overdue actions, repeats this cycle, and
verifications due. These follow §3.1–§3.6 and are built last, exactly as the role dashboards were.

### 3.8 How MPCP is served in production — **OD-I7** (N8)

This is the only part of Phase 4 with no business content at all, and it is the part most likely
to be done carelessly, so the constraints are written out. **One process is not a limitation to be
engineered around — it is what the data layer was built for:** the app lock refuses a second
process, `_daily_backup_loop` is correct only because of that lock, SQLite admits one writer, and
the migration runner asserts the rollback journal rather than WAL because the Phase 1 cross-file
transaction depends on it.

- **(a) RECOMMENDED — Waitress, one process, a thread pool.** Pure Python, runs on Windows (which
  the CI matrix and the owner's own machine both are), and fits every constraint above without
  changing one of them. The change is small: `serve()` hands `app` to `waitress.serve` instead of
  `app.run`, the thread count becomes configuration, and the deployment guide gains the section it
  does not have.
- **(b) Gunicorn with several workers.** Standard on Linux and wrong here: it would need the app
  lock to become leader election, the daily backup claimed by exactly one worker, and SQLite write
  contention handled — three new problems bought for throughput a department of this size cannot
  use. It also does not run on Windows.
- **(c) Stay on `app.run(threaded=True)`.** No request-size limits, no slow-client protection, and
  a server its own authors tell you not to deploy. This is N8, unfixed.

Two companions to (a), neither of them a decision: **TLS and request-size limits belong to a
reverse proxy** (nginx, or IIS on a Windows host), not to the application; and the deployment
guide must gain a production section, because today an operator following it end to end is still
running the development server.

### 3.9 Dependency pinning — **OD-I8** (the other half of N8)

- **(a) Leave it.** Direct dependencies pinned, transitive ones floating. A Jinja or Werkzeug
  point release can change behaviour between two installs of the "same" requirements file.
- **(b) RECOMMENDED — a compiled lock file with hashes**, installed with `--require-hashes`.
  Half a day's work with `pip-compile` or `uv`, and CI already proves the suite on two platforms,
  so a bad resolve is caught before it is deployed rather than after.
- **(c) Vendor the wheels into the repository.** Fully reproducible and offline-installable, which
  matters for an on-premises deployment with no outbound access; it also puts binaries in git,
  which Phase 0 spent its time taking out.

---

## 4. What approving this document causes

1. A migration adds the corrective-action table at the grain §3.1 chooses, with the fields §3.2
   chooses, plus the repeat threshold and verification window in `dept_settings` beside the
   submission window. Additive only; no existing result changes.
2. A service — not a route — owns "is this a repeat?" and "has this action been verified?", for
   the same reason `scoring_service` owns the verdict: the queue, the dashboard and any later
   notification must all get the same answer.
3. Capabilities for raising, owning and closing an action. Nobody verifies their own action, for
   the same reason nobody approves their own result.
4. The §2 repeat-count defect is fixed with a test that reproduces it first.
5. The management dashboard (§3.7).
6. Waitress, the production section of the deployment guide, and the lock file (§3.8, §3.9).
7. The Phase 4 gate: a security review, UAT, and two cycles in production.

**No scoring rule and no workflow rule changes.** Phase 4 reads both and writes neither.

## 5. Owner decisions

| ID | Decision | Draft recommendation | Owner's decision |
|---|---|---|---|
| OD-I1 | What an action hangs off (3.1) | (b) the CP and the employee, with its periods | Open |
| OD-I2 | What the record holds (3.2) | (b) root cause, action, owner, due date, state | Open |
| OD-I3 | When an action is required (3.3) | (c) on a repeat — **but see §6; the pilot should settle this** | Open |
| OD-I4 | Verification of effectiveness (3.4) | (c) derived **and** stated, in two columns, N = 3 buckets | Open |
| OD-I5 | What counts as a repeat (3.5) | (b) N consecutive periods, same CP and person, N = 2 — and (c) relapse as a second, louder signal | Open |
| OD-I6 | How an escalation is heard (3.6) | (a) on screen now, (b) next, (c) once a cycle has proved the content | Open |
| OD-I7 | How it is served (3.8, N8) | (a) Waitress, one process, behind a reverse proxy | **(a) accepted 2026-12-31 — built** |
| OD-I8 | Dependency pinning (3.9, N8) | (b) a lock file with hashes | **(b) accepted 2026-12-31 — built** |

**OD-I7 and OD-I8 are settled and shipped**, which is the whole of Phase 4 that needed no
business rule. `serve()` hands the app to waitress and refuses to fall back to Flask's
development server; `requirements.lock` and `requirements-dev.lock` pin every package with the
hash of every distribution published for that version, and Docker and CI install with
`--require-hashes`. `MPCP_DEPLOYMENT_GUIDE.md` gained the production section it did not have.
Defect **N8 is closed**. The §2 `repeat_failures` defect is fixed too — it is now keyed on the
checking point **and** the employee — which OD-I5 still has to build on, but which was wrong
whichever way that decision goes.

Three decisions from earlier phases are still open and are **not** Phase 4's: OD-W8 (what a
reviewer may read outside the queue), OD-W9 (whether a locked year stops a review transition),
and who besides a master_admin may read the audit trail. None blocks anything here.

## 6. What the pilot should measure

The pilot's purpose in the master plan is to close Phase 3 — two monthly cycles in one
department. It can close most of Phase 4's questions at the same time, at no extra cost, because
every figure below is already recorded by code that shipped. Nobody has to keep a tally; this is
a note of what to read afterwards and which decision each number settles.

| Figure | Where to read it | What it settles |
|---|---|---|
| Failures per cycle, per department | `/api/perf/exceptions` → `total_nc` | Whether §3.3 (c) is a saving or a rounding error |
| Share of failures that repeat | `repeat_failures`, **after the §2 defect is fixed** | OD-I3 and OD-I5's N |
| Whether repeats are consecutive or scattered | the periods on each repeat | OD-I5 (b) vs (a) |
| Days a failure waits between submitted and approved | `WF_*` rows in the audit log | Whether escalation (OD-I6) needs to be pushed or may be pulled |
| How many failures are rejected rather than approved | `WF_REJECT` vs `WF_APPROVE` counts | OD-I3 (a) vs (b): whether rejections are corrections or real problems |
| Whether anyone opens a reason twice for the same CP | `wf_reason` beside `cp_ref` | OD-I1: whether the result grain actually hurts |
| Evidence attached when nobody required it | the `evidence` table | Whether OD-W6 (a) held, and whether an action would need its own attachments |

If the two cycles produce numbers that contradict a recommendation above, the number wins and
this draft is rewritten. That is what it is for.
