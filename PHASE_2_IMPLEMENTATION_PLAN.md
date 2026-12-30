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

### 2b-2 — the browser (done)

`complianceSummary()` was the **third implementation of the volume formula**, in the browser,
used in 16 places; four more screens (Locations, Sectors and the two sector overviews) totalled
the cached `S.perf` rows inline without calling it, and the MP master's typed
`kpi_c/kpi_total` was a fifth figure, shown as an MP's headline number while the scored figure
sat under it as a footnote. All of them are gone.

- `index.html`: one `S.figures`, filled by `loadAll()` from `/api/analytics/summary`, read
  through `fig(group, ...path)` / `figKeys` / `figEntries`. `complianceSummary` and
  `compCard`'s volume arithmetic are deleted; `compCard` takes a figures object.
  Every screen shows the score and the submission rate together (policy 3.3), and
  missing months are visible as such rather than absent.
- `scoring_service.Rolled` carries `compliant` and `non_compliant`, so the ✓/✗ counts beside a
  score come from the same roll-up as the score. `app.py`'s `_counts` helper is deleted.
- `aggregation_service._rolled_cells` counts **results**, not cells: `scored` used to count
  cells while `missing` and `pending` counted rows, so `expected` mixed units and a month
  filed in full could read as "1 of 2 submitted".
- `/api/analytics/summary` also groups `by_emp_mp`, `by_loc` and `by_sector`; location and
  sector tagging is one `_tagged()` helper the three endpoints share.
- **A report with no FY filter now names its years** (`_all_fys`). `with_missing` can only
  derive what is missing per FY, so an unfiltered call returned the rows that exist and
  nothing about the ones that do not — every figure came back at a 100 % submission rate.
  The page loads `/api/analytics/summary` unfiltered, so this silently cancelled OD-S2 (a)
  on every screen. FYs registered in `perf_cache` count even with no results in them: that is
  exactly the year that owes twelve months and has filed none.
- `/api/analytics/summary_yoy` is **deleted**: it returned the same figures `summary` already
  groups by FY. The YoY tab had been reading its pre-2b key names since 2b-1 and showing
  nothing; its two FY selectors had never been wired up either.
- The last inline RAG band in `app.py` (the org-tree HTML export) now reads the band the
  scoring service returned, through one `_RAG_HEX` map.

- `tools/render_fixture.py` + `tools/render_check.mjs`: the page is one 7,000-line script
  with no test of its own, so these render every screen in a minimal DOM from the real API
  payloads. They are not in CI (which runs Python only) and are run by hand:
  `python tools/render_fixture.py && node tools/render_check.mjs`. They earned their place
  immediately — they found the unfiltered `/api/analytics/summary` reporting a 100 %
  submission rate on every screen, and the cascade tree's MP section rendering nothing at all
  because it read `emp.mps` while the endpoint nests MPs under each role.

**Gate (2b as a whole): passed.** The same entity shows the same figure on every screen; no
percentage formula survives in `app.py` or `index.html`; a test asserts the page calls no
analytics route the app does not serve.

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
- The per-record `compliant/total` arithmetic in the entry forms (`autoCalcPct`,
  `qeAutoCalc`, the Quick Entry payload) is the last division left in the browser. It is a
  single record's own share, not a roll-up across entities, and it belongs with the entry
  rewrite. (`qeAutoCalc` stopped predicting C/NC in 2b-1.)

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
