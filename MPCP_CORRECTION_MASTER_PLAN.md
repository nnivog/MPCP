# MPCP Correction Master Plan

Status: **DRAFT — awaiting owner approval.** No source code or database has been changed.
Baseline: *MPCP Application Audit Report* (2026-11-07) and the fresh inspection of 2026-11-08 (`AUDIT_FINDING_TO_CODE_MAPPING.md`).

## 1. Goal

Turn the existing MPCP into a dependable departmental performance management system: accurate scores from one engine, protected history, enforced accountability and a working improvement loop. The work is an incremental correction of the existing Flask + SQLite + single-page app, not a rewrite.

## 2. Ground rules

1. Work on a branch; nothing reaches `main` or the HuggingFace Space without owner review.
2. Back up every database before any migration or data transformation.
3. Schema changes only through numbered, idempotent migrations.
4. No scoring rule, tolerance, weightage formula or RAG band is invented. Business rules come from `MPCP_SCORING_POLICY.md` once the owner approves it.
5. Existing MPs, CPs, employees and performance records keep their meaning. Live master-data errors are reported, never silently corrected.
6. Every defect gets a regression test that first reproduces the failure, then passes after the fix. Tests run against real SQLite databases (temporary copies), not mocks.
7. A phase is closed only when its acceptance criteria pass and the results are recorded in `MPCP_TEST_RESULTS.md`.
8. No credential, key or password is printed in output, logs or documents.

## 3. Phases and gates

| Phase | Scope | Defects | Gate (all must pass) | Rough effort |
|---|---|---|---|---|
| **0. Secure** | Preserve uncommitted work; secrets out of git and Docker; forced admin password change; one data directory; HF persistence; tested backup and restore | N1, D7, N5, N9, D18, N10 | No factory password active; no signing key or DB tracked; restart keeps data; restore proven | 2–3 days |
| **1. Integrity** | Migration runner; stable IDs and unique keys; soft delete and version history; effective-dated assignments; person registry and transfers; permission service on every route; verified BS calendar; FY lock on every write path; atomic submission write; audit service; Creator crashes | D2–D6, D8, D13–D17, D21, D22, N2, N6, N7 | Every audit AUTHZ, LOCK, CONC, MD, CAL, DB test passes; no orphaned history; isolation holds | 3–4 weeks |
| **Policy gate** ✅ | Owner approves `MPCP_SCORING_POLICY.md` (direction, tolerance, weightage, missing data, overachievement, RAG bands, aggregation) | — | Signed-off policy document | **Passed 2026-12-28** (OD-S1 c, OD-S2 a, OD-S3 a, OD-S4 a) |
| **2. Scoring and entry** 🔄 *(code complete 2026-12-29; gate open — see below)* | Structured CP definition (type, direction, target, min/max, unit, tolerance, weight); one scoring service (the RAG bands live in it, per the approved policy §4); one submission service for every entry path and import; all reports read the scoring service | D1, D9–D12, D19, D20, N3, N4 | All CALC, AGG, IMP tests pass; one figure per entity on every screen; weight validation works → **PILOT READY** | 3–4 weeks |

**Phase 2's gate is the owner's to close, on the live databases.** Everything it asks of the code is
done and tested (2a–2d, PRs #5–#8). What remains cannot be done from here, because it is a set of
decisions about real checking points and a write to real results:

1. `python tools/rescore.py --review` — confirm the direction, target, unit and tolerance of every CP
   it lists (OD-S6), and settle OD-S7, OD-S8 and OD-S9 in `MPCP_SCORING_POLICY.md` §5.
2. `python tools/rescore.py --dry-run` — read the before/after. No stored score changes until this has
   been read (policy §4 item 3).
3. `python tools/rescore.py --apply --yes` — write it, behind the `pre-rescore` backup it takes.

The provisional-scores banner clears itself when step 3 finishes, and this row closes with it.

> **Fixed 2026-12-31, before the gate was attempted on live data.** Step 1 and step 3 could not have been completed as written: `rescore.py` read `tolerance_unset` from the m0008 *migration log* as well as from `cps`, and nothing ever clears that log — so a CP stayed flagged after its tolerance was set, `--review` never went clean and `--apply` refused for ever, naming CPs whose tolerance was already set. The gate item is a fact about the live table (`MPCP_SCORING_POLICY.md` 3.2), so that is now the only place it is read from. Two regression tests in `tests/test_phase2.py` reproduce the refusal first.

| **Workflow gate** | Owner approves `MPCP_WORKFLOW_POLICY.md` (who reviews and approves, what needs review, what unapproved results count for, amendments, deadlines, evidence) | — | Signed-off policy document | **PASSED 2026-12-30 — OD-W1…OD-W6 decided. OD-W8 and OD-W9 are questions about behaviour that already ships** |
| **3. Workflow** | Draft → Submitted → Under Review → Approved / Rejected → Resubmitted; evidence; amendments to approved data; expected-submission calendar per frequency; full audit trail; role-specific dashboards | Missing features | One department completes 2 monthly cycles in the pilot | **Code complete — 3a, 3b, 3c and 3d built. The row closes on two monthly cycles in the pilot** |
| **Improvement gate** | Owner approves `MPCP_IMPROVEMENT_POLICY.md` (what an action hangs off, what it holds, when it is required, how effectiveness is verified, what counts as a repeat, how an escalation is heard, how MPCP is served) | — | Signed-off policy document | **Drafted 2026-12-31 — OD-I1…OD-I8 open; §6 lists the pilot figures that settle them** |
| **4. Improvement loop** | CAPA module with verification of effectiveness; repeat-deviation detection and escalation; management dashboard; production hardening (WSGI server, pinned deps) | Missing features, N8 | **PRODUCTION READY** review: security review, UAT, 2 cycles in production | 3–4 weeks |

Effort figures assume one developer working with Claude Code and are planning estimates, not commitments.

## 4. Target structure (reached gradually)

```
app.py                      thin: app factory, blueprint registration
config.py                   env-driven settings (DATA_DIR, SECRET_KEY, cookie flags)
database/connection.py      get_db / get_master_conn (moved, same behaviour)
database/migrations/        0001_… numbered migrations + runner
services/permission_service.py   capabilities + decorators
services/calendar_service.py     verified BS calendar, FY, quarter, lock check
services/audit_service.py        structured audit with old/new values
services/submission_service.py   Phase 1: atomic write + lock + ownership; Phase 2: full validation
services/scoring_service.py      Phase 2
services/aggregation_service.py  Phase 2
routes/*.py                 blueprints, moved route-by-route without behaviour change
tests/                      pytest integration tests on temp DB copies
```

Phase 1 creates `config.py`, `database/`, the Phase 1 services and `tests/`. Routes stay in `app.py` during Phase 1 and call the services; moving them into blueprints is mechanical and happens in Phase 2, when the entry routes are rewritten anyway.

## 5. Required project documents

| Document | Created | Updated |
|---|---|---|
| `MPCP_CORRECTION_MASTER_PLAN.md` (this) | Now | Each gate |
| `MPCP_DEFECT_TRACKER.md` | Start of Phase 0 (from the mapping doc) | Every fix |
| `MPCP_DATABASE_MIGRATION_PLAN.md` | Start of Phase 1 (from the risk doc) | Every migration |
| `MPCP_SCORING_POLICY.md` | Drafted and **approved 2026-12-28** | Policy changes |
| `PHASE_2_IMPLEMENTATION_PLAN.md` | At the Policy gate, 2026-12-28 | Each checkpoint |
| `MPCP_WORKFLOW_POLICY.md` | Drafted 2026-12-30, **awaiting the owner's decisions** | Policy changes |
| `PHASE_3_IMPLEMENTATION_PLAN.md` | At the Workflow gate | Each checkpoint |
| `MPCP_TEST_RESULTS.md` | Phase 0 | Every test run that closes a defect |
| `MPCP_CHANGELOG.md` | Phase 0 | Every change |
| `MPCP_DEPLOYMENT_GUIDE.md` | Phase 0 | Deployment changes |
| `MPCP_IMPROVEMENT_POLICY.md` | Drafted 2026-12-31, **deliberately not ready to approve** — several of its decisions want the pilot's numbers (§6) | Policy changes |

## 6. Decisions only the owner can make

Collected in `PHASE_0_AND_PHASE_1_IMPLEMENTATION_PLAN.md` §Owner decisions. The scoring-policy questions (tolerance, weightage method, missing-month treatment, overachievement, RAG bands, reviewer and approver per department) block Phase 2, not Phase 0 or 1.

Still open:

- **Phase 2's gate** — OD-S6 (direction, target and tolerance of every live CP), plus OD-S7, OD-S8 and OD-S9 raised during 2c. Run `python tools/rescore.py --review`, then `--dry-run`, then `--apply`. The code is merged; this is the last thing between here and PILOT READY.
- **Phase 3's gate is passed.** OD-W1 to OD-W6 are all decided, and the lifecycle (3a), the review queue (3b), the role-aware dashboard band (3d) and the submission calendar (3c-1) are built on them. All four checkpoints are built; what remains is the pilot's two monthly cycles, which close the row. **OD-W8** (whether a reviewer reads their reports' results outside the review queue) and **OD-W9** (whether a locked year stops a review transition) stay open as questions about behaviour that already ships; either can change later without a migration.
- **Phase 4's gate** — OD-I1 to OD-I8 in `MPCP_IMPROVEMENT_POLICY.md`. Drafted before the pilot and left open on purpose: §3.3 and §3.5 ask how many failures repeat, and nobody knows yet. §6 of that document names the figure that answers each one and where the shipped code already records it, so the pilot can be read as the experiment rather than re-run as one.

## 7. Readiness definitions

- **Pilot ready:** Phase 0, 1 and 2 gates passed; scoring policy approved; backup/restore and deployment persistence verified.
- **Production ready:** additionally Phase 3 and 4 gates passed, security review done, UAT signed off, two monthly cycles completed successfully.
