# Phase 2 — Scoring and Entry: Implementation Plan

Gate passed: `MPCP_SCORING_POLICY.md` approved 2026-12-28 (OD-S1 c, OD-S2 a, OD-S3 a, OD-S4 a).
Scope from `MPCP_CORRECTION_MASTER_PLAN.md` §3: D1, D9, D10, D11, D12, D19, D20, N3, N4.
Exit: **PILOT READY** — one figure per entity on every screen, weight validation working,
the provisional-scores banner gone.

Phase 2 lands as four checkpoints, each with its own test gate and merge, as Phase 1 landed
as 1a and 1b. The policy is the specification; nothing below may add a rule that is not in it.

## 2a — The engine (this checkpoint)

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

- Every report, dashboard, widget and export reads `scoring_service`. Both roll-up families in
  `app.py` are deleted: volume (`analytics_summary`, `analytics_widget`, `org_tree`,
  `hod_rollup`, `summary_yoy`) and status share (`employee_trend`, `analytics_by_sector`,
  `master_summary`).
- `expected_periods(db, emp_id, cp_id, fy)` derives what was expected from the effective-dated
  assignment and the CP frequency, so a missing month becomes `MISSING` rather than absent
  (OD-S2 a). Achievement and submission percentages are shown together, always.
- The ~15 inline RAG copies in `index.html` are replaced by one helper reading the service's
  bands; `0 %` renders red, not grey (D20).
- `analytics_by_location` queries the real column instead of the non-existent `perf.loc`, and
  its exception is no longer swallowed (D19). `ORDER BY bs_month` becomes BS month order, not
  alphabetical (D20).
- A CP with an unset tolerance shows *"tolerance not set"* in place of a figure, and counts as
  submitted.

**Gate:** the same entity shows the same figure on every screen (a test that walks all report
endpoints for one employee and asserts one value); AGG tests pass; the dry-run recompute report
of 2d is produced but not applied.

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
| 2b touches ~9 report endpoints at once | One endpoint per commit, each with its assertion that the figure matches the service. |
| The banner comes off before the figures are trusted | Banner removal is in 2d, after the OD-S6 review, not in 2b. |
