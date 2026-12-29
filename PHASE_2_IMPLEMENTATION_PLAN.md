# Phase 2 — Scoring and Entry: Implementation Plan

Gate passed: `MPCP_SCORING_POLICY.md` approved 2026-12-28 (OD-S1 c, OD-S2 a, OD-S3 a, OD-S4 a).
Scope from `MPCP_CORRECTION_MASTER_PLAN.md` §3: D1, D9, D10, D11, D12, D19, D20, N3, N4.
Exit: **PILOT READY** — one figure per entity on every screen, weight validation working,
the provisional-scores banner gone.

Phase 2 lands as four checkpoints, each with its own test gate and merge, as Phase 1 landed
as 1a and 1b. The policy is the specification; nothing below may add a rule that is not in it.

## 2a — The engine (done)

Pure logic and the backfill, with no screen touched, so it can be reviewed on its own.

- `database/migrations/m0008_scoring.py`: structured CP fields (`metric_type`, `direction`,
  `target_val`, `min_val`, `max_val`, `unit`, `tolerance_pct`, `weight`) and the stored
  `perf.achievement_pct` / `perf.score_pct`. Parses `cps.target` **once** with a strict parser
  that refuses ranges and compound targets instead of corrupting them (D11), keeps the
  original text verbatim, seeds `direction` from the old unit heuristic, and reports every CP
  for review: `direction_seeded`, `tolerance_unset`, `target_unparsed`, `unit_missing`.
  It assigns no tolerance — OD-S1 (c) leaves no default anywhere.
- `services/scoring_service.py`: `score_row`, `rag`, `resolve_weights`, `check_weights`,
  `roll_up`. The only place a figure is computed.
- `database/demo.py`: demo CPs carry the structured fields a CP created today must have,
  with weights totalling 100.
- `tests/test_phase2.py`: 27 tests, each naming the policy clause or defect it holds down.

**Gate:** `tests/test_phase2.py` green; the full suite green on Windows and Linux; no
behaviour change visible in the app (nothing reads the new service yet).

## 2b — One figure everywhere (D10, D19, D20)

### 2b-1 — the server (done)

- `services/aggregation_service.py`: `load`, `score`, `expected_periods`, `assignments`,
  `with_missing`, `rolled`, `aggregate`. It decides which rows a report is about, which rows
  should exist and do not, and how figures combine; `scoring_service` decides what one result
  is worth.
- Every figure-producing endpoint now reads it, through `_scored_rows()` / `_figures()` /
  `_grouped()` in `app.py`: `analytics_summary`, `analytics_summary_yoy`, `analytics_widget`,
  `analytics_by_location`, `analytics_by_sector`, `employee_trend`, `org_tree`, `hod_rollup`,
  `master_summary`, and the `org_tree_html`, `team_mpcp_excel` and `sector_summary_excel`
  exports. **No `SUM(compliant)/SUM(total)` and no `COUNT(status='C')/COUNT(*)` remains in
  `app.py`** — a grep test holds that.
- Missing months are real rows (OD-S2 a), derived from the effective-dated assignment and the
  CP frequency, scoped to what the caller asked about, and carrying their CP's weight.
- Every report returns the score and the submission rate together (policy 3.3).
- `index.html`: the ~15 inline RAG copies become one block (`RAG_GREEN`, `RAG_AMBER`,
  `ragBand`, `ragColor`, `pc`, `pctBadge`); 0 % is red, not grey (D20). `qeAutoCalc` no longer
  guesses C/NC from a hardcoded `>= 95`.
- D19 needed nothing: `analytics_by_location` was already fixed under OD-DM16.

### 2b-2 — the browser (remaining)

`complianceSummary()` in `index.html` is a **third implementation of the volume formula**, in
the browser, and the Dashboard and Reports tabs use it in **17 places**, computing their
figures from the cached `S.perf` rows instead of asking the server. While it stands, those two
tabs still show the old number even though every endpoint now returns the policy one.

The fix is not to port the policy into JavaScript — that would be the second formula the
policy forbids. Those tabs must read `/api/analytics/summary`, which 2b-1 converted and which
already returns `by_fy`, `by_month`, `by_mp`, `by_cp` and `by_emp`. The work is rebuilding
`renderReport()` and the dashboard cards around those figures and deleting
`complianceSummary`, plus the `pct_c`/`tot`/`comp` destructuring at each call site.

**Gate (for 2b as a whole):** the same entity shows the same figure on every screen, asserted
by a test that walks the report endpoints for one employee; no percentage formula left in
`app.py` or `index.html`; AGG tests pass.

## 2c — Entry, validation and import (D1, D9, D12, N3, N4)

- `submission_service` validates against the structured CP: direction, target, bounds, unit.
  `calc_status` and `parse_target` are deleted.
- Creating or editing a CP requires `direction` and `tolerance_pct`; the API returns
  `400 tolerance_required`. Weight validation per (employee, MP, FY) via `check_weights`,
  naming the actual sum, never rescaling (OD-S3 a).
- D9: corrections no longer accumulate — Phase 1 made `replace` explicit, Phase 2 makes it the
  only correction path.
- D12: `import_perf` reads the documented `Actual_Val` key, and the CSV path stops creating a
  fresh `uid()` per row behind `INSERT OR IGNORE`.
- N3: the two Quick Entry save implementations in `index.html` become one, sending one payload.
  N4: the duplicate `qeUpdateFY` is removed.
- `qeAutoCalc` still decides C/NC in the browser with a hardcoded `>= 95`. The client cannot
  know the status — it depends on the CP's direction and tolerance — so the field stops
  predicting and shows what the server returns. Left in place by 2b deliberately: changing it
  changes entry behaviour, which belongs here.

**Gate:** CALC and IMP tests pass; a CP without a tolerance cannot be saved; weights that do
not total 100 are refused with the sum named.

## 2d — Recompute and the gate

- `tools/rescore.py --dry-run`: recomputes every existing `perf` row through the service and
  reports the before/after difference **before** anything is written (policy §4 item 3). The
  owner reviews it; only then does `--apply` write, inside one backed-up transaction.
- The OD-S6 review: the owner confirms direction, target and tolerance for every live CP from
  the `migration_report` listing. Zero CPs with an unset tolerance is a gate item.
- The provisional-scores banner (Phase 1 step 1.12) is removed — one constant in `index.html`.
- `MPCP_TEST_RESULTS.md` updated; `MPCP_CORRECTION_MASTER_PLAN.md` Phase 2 row closed.

**Gate:** PILOT READY per the master plan §7 — Phase 0, 1 and 2 gates passed, scoring policy
approved, backup/restore and deployment persistence verified.

## Risks

| Risk | Handling |
|---|---|
| Scores move when the policy lands | Nothing is written until the 2d dry run is reviewed. Equal default weights and per-CP tolerances mean the owner chooses every value that moves a figure. |
| A live CP has an unreadable target | Reported by the migration, never guessed. That CP shows "tolerance not set" / no score rather than a wrong one. |
| 2b touches ~12 figure-producing endpoints | Converted together in 2b-1 behind two helpers, with a grep test asserting no formula survives in `app.py`, rather than twelve near-identical commits. |
| The Dashboard and Reports tabs still show the old figure until 2b-2 | They compute in the browser from cached rows; the provisional-scores banner is still up, and it stays up until 2d. |
| The banner comes off before the figures are trusted | Banner removal is in 2d, after the OD-S6 review, not in 2b. |
