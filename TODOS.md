# TODOS

Deferred work collected by the /autoplan review of `PHASE_0_AND_PHASE_1_IMPLEMENTATION_PLAN.md` (2026-11-10). Nothing here is in Phase 0 or Phase 1 scope.

## Infrastructure

### CI workflow running the tests on Windows and Linux

**What:** A GitHub Actions workflow that runs `pytest` on Windows and Linux for every push to a fix branch.

**Why:** The Phase 0 gate checks both operating systems by hand once; later changes could break one platform unnoticed.

**Context:** Deferred in the DX review (decision 33). The test suite and the shared CLI contract come from Phase 0 steps 0.10 and 0.13. Start from the existing `.github/workflows/` folder.

**Effort:** S
**Priority:** P2
**Depends on:** Phase 0 test harness (0.10)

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

### Audit-log viewer with entity and department filters

**What:** A filtered, paginated audit log screen.

**Why:** The audit trail becomes much richer in Phase 1 (old/new values, reasons) but is only readable as raw rows.

**Context:** Deferred in the CEO review (E6) to Phase 3, alongside the approval workflow.

**Effort:** M
**Priority:** P2
**Depends on:** Phase 1 audit service (1.10)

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

## Completed
