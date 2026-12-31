# TODOS

Deferred work collected by the /autoplan review of `PHASE_0_AND_PHASE_1_IMPLEMENTATION_PLAN.md` (2026-11-10). Nothing here is in Phase 0 or Phase 1 scope.

## Infrastructure

### Scheduled automatic daily backup

**What:** Run `tools/backup.py` on a daily schedule.

**Why:** Phase 0 delivers manual, pre-migration and pre-delete backups only.

**Context:** Deferred in the CEO review (E5). Needs care once a multi-worker server exists (N8). On HF there is no cron, so it may need an in-process timer guarded by the app lock.

**Effort:** M
**Priority:** P2
**Depends on:** Phase 0 backup tooling (0.9)

### Cache `/api/health` row counts

**What:** Cache or rate-limit the per-table row counts in `/api/health`.

**Why:** Each call opens every department DB; negligible now, costly with many departments.

**Context:** Deferred in the Eng review (decision 40). Revisit when there are more than 10 departments.

**Effort:** S
**Priority:** P3
**Depends on:** Phase 0 health endpoint (0.11)

## Admin

### Security-status panel in the admin UI

**What:** An admin panel showing factory-password status, key source, cookie settings and last backup.

**Why:** Makes the `/api/health` facts visible without calling the API.

**Context:** Deferred in the CEO review (E4); `/api/health` covers the need for now.

**Effort:** M
**Priority:** P3
**Depends on:** Phase 0 health endpoint (0.11)

### Who may read the audit trail

**What:** Decide whether a department head or admin may read their **own department's** audit
trail, and widen `audit.view` (or add a scoped capability) if so.

**Why:** The viewer below now exists, but only a master_admin can open it. Under OD-W3 (b) an
approval moves no figure, so the trail is where a head would see that review is actually
happening — and today they cannot.

**Context:** Raised building the viewer. Deliberately not decided in code: who may read an audit
trail is an access-control decision, and ground rule 4 keeps those with the owner. Every row
already carries `dept_code`, so a scoped read is a filter, not a schema change.

**Effort:** S
**Priority:** P2
**Depends on:** the audit-log viewer (done)

## Design

### Design system document and accessibility pass

**What:** Create DESIGN.md (via /design-consultation) and specify keyboard focus order, `aria-live` error regions and 44 px touch targets for the whole app.

**Why:** The design review rated responsive/accessibility at 6/10; fixing only the new dialogs would be inconsistent.

**Context:** Deferred in the design review (decisions 26 and 27). Existing tokens live in `index.html` `:root`.

**Effort:** M
**Priority:** P2
**Depends on:** None

## Strategy

### Buy-vs-build note

**What:** One paragraph naming MPCP's real differentiators (BS calendar, HOD cascade Creator, Excel round-trip) versus OKR/performance SaaS tools.

**Why:** Keeps later scope (CAPA, evidence, approvals) focused on what justifies custom software.

**Context:** Raised by the CEO voice (F12), deferred as outside this plan's blast radius.

**Effort:** S
**Priority:** P3
**Depends on:** None

## Data management

Deferred by the /autoplan review of `MPCP_DATA_MANAGEMENT_PLAN.md` (2026-11-15). Nothing here is in that plan's DM-0..DM-6 scope.

### Read-only NAV connector or on-prem extractor

**What:** Read the `Report_*` datasets straight from the NAV 2013 R2 SQL database, or from a small on-prem extractor that writes C.0 CSVs to a share, instead of an Excel export.

**Why:** It removes the manual Power Query refresh and export step, and the Data Model-only workbook problem.

**Context:** Deferred in the CEO review (E4, decision 5). It needs a new driver dependency, read-only DB credentials and DBA approval. Compare it with DM-5 file sources once OD-DM1 (on-prem hosting) and OD-DM15 (ERP migration) are answered.

**Effort:** L
**Priority:** P2
**Depends on:** DM-3 and DM-4 shipped; OD-DM1; OD-DM15

### Notifications for refresh failures and items needing review

**What:** Email or in-app notification when a refresh ends `failed`, `unavailable` or `needs_review`, or when a batch awaits review.

**Why:** Today the status shows only in the External Sources list and the Needs attention strip.

**Context:** Deferred in the CEO review (E6, decision 7); there is no mail infrastructure. The badge count from F.7.3 covers the in-app case.

**Effort:** M
**Priority:** P3
**Depends on:** DM-5/DM-6; a mail relay

### Snapshot datasets (Vehicle Stock ageing)

**What:** Support datasets with no event date and no CP link, such as `Report_Vehicle Stock` ("Ageing Today"), as dated snapshots.

**Why:** Stock ageing is reported today, but the plan's event-window and missing logic does not fit a snapshot.

**Context:** Excluded in the CEO review (C.3 "not in this plan"). It needs its own key (snapshot date + VIN) and no derivation into `perf`.

**Effort:** M
**Priority:** P3
**Depends on:** DM-3

The design-system item above (DESIGN.md via /design-consultation) also covers the new Data Manager sub-tabs (F.7).

## Scoring (deferred out of Phase 2)

### A design pass over the Phase 2 screens

**What:** Look at the rewritten screens with a designer's eye, and check the staff and master-admin views and the print styles.

**Why:** `tools/browser_check.py` now drives all 12 screens in a real browser and proves they work — no JavaScript errors, no broken figures, every chart painted, one figure per entity. It says nothing about whether they *look* right, and it signs in as a department admin only.

**Context:** The functional browser pass is done and recorded in `docs/browser-checks.md`. What is left is judgement, not automation.

**Effort:** S
**Priority:** P2
**Depends on:** Phase 2

### Cross-row weight validation in the CP Excel import

**What:** Refuse an import that leaves an MP's CP weights off 100.

**Why:** The CP import validates direction and tolerance per row, but weights are an invariant *across* the rows of one MP and `master_import`'s engine is row-at-a-time. An import can leave an MP unscoreable.

**Context:** Deliberately left in 2c. It fails visibly — `resolve_weights` refuses to half-guess the split, so the MP reports no score and the CP list shows which CPs carry a weight — but the import does not refuse it. The fix is a post-apply check per touched MP in the import engine, which is a change to that engine rather than to the policy.

**Effort:** M
**Priority:** P2
**Depends on:** Phase 2c

## Completed

- **Audit-log viewer with entity and department filters** (2026-12-31). Deferred from Phase 1
  "to Phase 3, alongside the approval workflow", and built there: `GET /api/audit_log` filters by
  action or entity prefix, target, department, actor, free text and a date range, and pages by id
  rather than offset so a row arriving while someone reads cannot be shown twice. The screen is
  Master Setup → Audit Log, gated on `audit.view`. `m0013_audit_index` indexes the columns it
  filters on: the trail had an index on `ts` only, which is what an append-only writer needs and
  not what a reader does. Who else may read it is the open question above.
