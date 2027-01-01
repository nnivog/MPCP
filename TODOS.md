# TODOS

Deferred work collected by the /autoplan review of `PHASE_0_AND_PHASE_1_IMPLEMENTATION_PLAN.md` (2026-11-10). Nothing here is in Phase 0 or Phase 1 scope.

## Infrastructure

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

### Migrate the inline styles onto the spacing and type tokens

**What:** `index.html` carries ~999 inline `style=` attributes with raw pixel spacing. Move them
onto `--space-*` / `--fs-*` or onto classes.

**Why:** The scales exist and the stylesheet uses them, so the system is real in CSS and advisory
in markup. Until the inline styles follow, a token change reaches only part of the app — and the
print stylesheet works precisely by re-pointing tokens, so anything still hard-coded is invisible
to it.

**Context:** Deliberately out of the 2027-01-01 visual pass: it is mechanical, touches almost every
screen, and deserves its own diff. `DESIGN.md` §4 records it.

**Effort:** M
**Priority:** P3
**Depends on:** DESIGN.md (done)

### Chart colours do not come from the design tokens

**What:** Chart.js is configured in JavaScript with its own colour literals. Feed it the tokens
(read them from `getComputedStyle(document.documentElement)`).

**Why:** A chart and a badge showing the same status can disagree, and charts cannot follow the
print palette — which is why they keep a dark panel on paper.

**Context:** `DESIGN.md` §7 and §8.

**Effort:** S
**Priority:** P3
**Depends on:** DESIGN.md (done)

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

### The accessibility audit races Tom Select

**What:** `tools/browser_check.py` intermittently reports `unlabelled input #ef-level-ts-control`
on the `team-add-member` screen. Wait for Tom Select to finish wiring the label's `for` before
auditing an open dialog, rather than auditing whatever the DOM holds at that instant.

**Why:** It fails about one run in two on that screen, so a real accessibility regression there
would be indistinguishable from the noise. The page itself is correct — Tom Select does set
`for="ef-level-ts-control"`, just not before the audit looks.

**Context:** Seen 2026-12-31 while confirming the waitress change in a browser; the next run of
the same command passed. Not in CI, which runs pytest only, so it costs nobody a red build — it
costs the checker its authority, which is worse.

**Effort:** S
**Priority:** P2
**Depends on:** the accessibility pass (done)

## Completed

- **Visual design pass and `DESIGN.md`** (2027-01-01). `--muted` raised to `#8793B1`: it failed
  WCAG AA on five of the six surfaces it is used on. A 12px type floor across 211 strings that
  were 8-11px, and a real type scale. 58 light-theme backgrounds and their 78 dark foregrounds
  replaced with status tints, which is what removed the cream blocks from the exception panel.
  Three responsive tiers instead of one, with zero horizontal overflow verified at 1024, 760 and
  420px. A print stylesheet where there was none — the app used to print its dark interface —
  done by re-pointing the tokens at paper. The org-chart popup now states its own colours instead
  of borrowing two that were undefined in it.

- **`repeat_failures` keyed on the person as well as the checking point** (2026-12-31). It was
  pooled over the whole department, so two people each failing a CP once were reported as a
  repeat and one person failing it twice looked identical. Phase 4 proposes to trigger a required
  corrective action off that number, so it had to mean one thing first. The chips on the
  exception panel now name who. Still a yearly tally rather than a run of consecutive periods —
  that is OD-I5, and it is open.
- **Production hardening, the half of N8 that needed no decision** (2026-12-31). `serve()` hands
  the app to waitress with `MPCP_THREADS` threads and refuses to fall back to Flask's development
  server; `requirements.lock` and `requirements-dev.lock` pin every package, direct and
  transitive, with the hash of every published distribution, and Docker and CI install with
  `--require-hashes`; `MPCP_DEPLOYMENT_GUIDE.md` gained the production section it never had.

- **Accessibility pass** (2026-12-31), the half of the design TODO that is standards rather than
  taste. Every control has an accessible name; no target is under 24×24 CSS pixels (WCAG 2.2 AA
  2.5.8); a dialog is a real `role="dialog"` that takes focus, keeps Tab inside, closes on Escape
  and gives focus back to whatever opened it; and the region every error arrives in is announced.
  Labels are linked to their controls by one rule — this page builds almost all of its markup
  from template strings, and writing `for` into forty of them would fix today's forms and miss
  every one added after. `tools/browser_check.py` asserts all of it on every screen for three
  different users, which is what keeps it true. **Not covered:** whether a screen looks right,
  responsive behaviour, print styles — see the design pass above.

- **Scheduled automatic daily backup** (2026-12-31). An in-process timer in the serving process —
  which is the only one that can exist, because the app lock is taken before bootstrap. The
  decision lives in `backup.daily_due` and is keyed on the **date**, not on an interval, so a
  restart catches a day up instead of skipping it and a long uptime cannot drift; the thread just
  asks every minute. Time of day is `MPCP_BACKUP_DAILY_AT` (02:00 by default, empty to turn off),
  and a value that is not a time stops the app rather than becoming a silent default. **If a
  multi-worker server arrives (N8), this needs revisiting** — the app lock is what makes "one
  process" true today.

- **Cross-row weight validation in the CP Excel import** (2026-12-31). The rows were validated
  one at a time, but a weight is an invariant *across* the rows of one MP, so a file could be
  correct row by row and still leave an MP that produces no score. `master_import.assert_weights`
  runs after the rows are applied and inside their transaction, so it reads what the MP would
  really hold rather than simulating `_apply` a second time; a violation rolls the whole import
  back and names the managing points and their CP weights. The MP a CP *leaves* is checked too,
  because it can be unbalanced by a file that never mentions it.

- **Audit-log viewer with entity and department filters** (2026-12-31). Deferred from Phase 1
  "to Phase 3, alongside the approval workflow", and built there: `GET /api/audit_log` filters by
  action or entity prefix, target, department, actor, free text and a date range, and pages by id
  rather than offset so a row arriving while someone reads cannot be shown twice. The screen is
  Master Setup → Audit Log, gated on `audit.view`. `m0013_audit_index` indexes the columns it
  filters on: the trail had an index on `ts` only, which is what an append-only writer needs and
  not what a reader does. Who else may read it is the open question above.
