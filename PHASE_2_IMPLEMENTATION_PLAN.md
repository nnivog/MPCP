# Phase 2 — Scoring and Entry: Implementation Plan

Gate passed: `MPCP_SCORING_POLICY.md` approved 2026-12-28 (OD-S1 c, OD-S2 a, OD-S3 a, OD-S4 a).
Scope from `MPCP_CORRECTION_MASTER_PLAN.md` §3: D1, D9, D10, D11, D12, D19, D20, N3, N4.
Exit: **PILOT READY** — one figure per entity on every screen, weight validation working,
the provisional-scores banner gone (it now clears itself when the last tolerance is set and the
stored results have been rescored).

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

## 2c — Entry, validation and import (done) (D1, D11, D12, N3, N4)

D9 and most of D12 turned out to be closed already: Phase 1 routed every write, including both
file imports, through `check_write` + `_upsert_perf`, so corrections no longer accumulate, the
`INSERT OR IGNORE` + fresh `uid()` duplication is gone and `import_perf` already read
`Actual_Val`. What 2c adds is the policy itself.

- `submission_service`: **`calc_status` and `parse_target` are deleted.** A result's status
  comes from `scoring_service.score_row` against the CP's own `direction`, `target_val`,
  bounds and `tolerance_pct`, and `perf.achievement_pct` / `perf.score_pct` are written with
  it. The separate `>= 95 %` rule an *accumulated* row used is gone too — the same CP was
  judged two different ways depending on how often it was filed.
- D1, twice over: an omitted actual is stored as NULL and scored `PENDING_POLICY` with reason
  `no_actual` instead of becoming a measured `0.0`, and the free-text `cps.target` is never
  parsed again — the CP's structured unit and target are the source (D11).
- A CP cannot be **saved** without a direction and a tolerance: `400 direction_required` /
  `400 tolerance_required`, with no default anywhere (OD-S1 c). A tolerance of `0` is accepted
  and stored as `0`. A `range` CP needs both bounds. An edit merges with what is stored, so a
  PUT that changes a title keeps the definition and a PUT that blanks the tolerance is refused.
- Weights are validated per MP through `check_weights`, naming the actual sum and never
  rescaling (OD-S3 a). A CP joining an MP whose weights are already set must state its share.
- **All four CP creation paths** enforce it, not just the form: the API, the Excel import
  (`Direction` and `Tolerance_Pct` required on insert, with `num` and `choice:` column kinds
  added to `master_import`), the MPCP Creator canvas (which gained direction, tolerance and
  weight controls and whose "Perf Ready" badge now means scoreable), and the demo seed.
- `/api/perf/exceptions` is scored through the service rather than selected on the stored
  `perf.status`, which a later change to a CP's tolerance left stale; it also lists the months
  that were never filed, and each row carries its CP's direction so the screen stops reading
  the direction off the unit string.
- N3: the two Quick Entry save paths became one `qeSubmit()`. They read overlapping element
  ids, tracked the period in two different variables, and the inline panel **sent no actual
  value at all** — so every result entered there was scored against nothing. Both forms now
  collect the actual, which is the field the score is measured from.
- N4: `qeUpdateFY` was defined twice and the second definition silently replaced the first.
  One `qeSetPeriod` now fills whichever fields are on screen.
- The browser's own copy of `calc_status` — `qeUpdateStatus` and `qeUpdateTarget`, which
  digit-parsed the target, guessed the direction from `day|hour|hr` and applied ±5 % — was
  unreachable dead code and is deleted. The entry forms state the CP's rule instead of
  predicting a verdict, and say "tolerance not set" where the policy asks for it (3.2).
- `statusBadge` stops rendering an unscored result as NC: the rule is missing, not the
  submission.

**Gate: passed.** A CP without a tolerance cannot be saved; weights that do not total 100 are
refused with the sum named; CALC and IMP tests pass.

**One validation gap, deliberately left:** the Excel import checks direction and tolerance per
row, but weights are an invariant *across* the rows of one MP and the import engine is
row-at-a-time, so an import can leave an MP's weights not totalling 100. It fails visibly
rather than silently — `resolve_weights` refuses to half-guess the split, so the MP reports no
score at all and the CP list shows which CPs carry a weight and which do not — but the import
does not refuse it. Wiring a cross-row invariant into the declarative engine is a change to
that engine, not to the policy, so it waits for the 2d dry run, which lists every CP's values
for the owner anyway.

**Three decisions 2c could not make** are recorded in `MPCP_SCORING_POLICY.md` §5 as OD-S7
(which rule governs a dataset-fed CP), OD-S8 (what a C/NC/NA override is allowed to move, which
2b quietly changed) and OD-S9 (the actual of a month filed more than once, where `max` was
never chosen by anyone). None is invented in code; each is left as it was and listed for the
owner with the 2d dry run.

## 2d — Recompute and the gate (code complete; the gate is the owner's to close)

- `tools/rescore.py`, with the three modes the policy's §4 item 3 implies:
  - `--review` lists every CP whose tolerance, direction, target or unit is unset or was only
    guessed by the m0008 migration, with what the migration said about each. **This is the
    OD-S6 listing.** It exits 3 (*findings a person must look at*, `tools/_cli.py`) while any
    live CP has no tolerance, which is the Phase 2 gate item.
  - `--dry-run` recomputes every stored result through `scoring_service` and reports what
    would change — grouped by kind (`C -> NC`, `C -> not scored`, `figure only`), by reason,
    by CP, with a sample of rows and the full set under `--json`. It writes nothing.
  - `--apply --yes` writes it, after a `pre-rescore` backup, one transaction per database. It
    is **refused while any live CP has no tolerance**: rescoring then would replace real C/NC
    verdicts with "not scored" wholesale, before the rules they are waiting for exist. It is
    idempotent — a second run reports nothing to change.
  - `pre-rescore` joins `PINNED_KINDS`, so the only way back from a write that cannot be
    undone survives backup rotation, for the same reason `pre-migration` is pinned.
  - The dry run names **every row whose stored C/NC/NA the rescore would replace**. Nothing
    marks a status as overridden — `_upsert_perf` stores `override or scored['status']` — so a
    dept_admin's deliberate correction and a stale pre-policy status are indistinguishable
    here, and the rescore would overwrite both. That is OD-S8, and it is the line in the dry
    run the owner most needs to read.
- **The provisional-scores banner is now true rather than hardcoded.** Step 1.12 set
  `provisional_scores = True` until the policy shipped. The policy is approved, so the server
  says what is actually outstanding — *N checking points have no tolerance* or *N results have
  not been rescored* — and the banner **disappears on its own** when neither is true. That is
  the Phase 2 gate, made visible on the dashboard, instead of a constant somebody deletes on
  trust.
- `tolerance_required`, `direction_required` and `weights_invalid` are registered in
  `services/errors.py` and documented in `docs/errors.md`. They were introduced in 2c and
  should have been registered there; the `type` link in the problem body pointed at a heading
  that did not exist.

### What is left, and it is not code

The gate needs the owner, on the live databases:

1. `python tools/rescore.py --review` — confirm the direction, target, unit and tolerance of
   every CP it lists (OD-S6), and decide OD-S7, OD-S8 and OD-S9 in
   `MPCP_SCORING_POLICY.md` §5.
2. `python tools/rescore.py --dry-run` — read the before/after. **No score changes until this
   has been read.**
3. `python tools/rescore.py --apply --yes` — write it, behind the backup it takes.

The banner clears itself when step 3 finishes, and `MPCP_CORRECTION_MASTER_PLAN.md`'s Phase 2
row closes with it. Until then Phase 2 is code complete and its gate is open: the figures are
correct for the rules that are set, and the screens say so.

## Risks

| Risk | Handling |
|---|---|
| Scores move when the policy lands | Nothing is written until the 2d dry run is reviewed. Equal default weights and per-CP tolerances mean the owner chooses every value that moves a figure. |
| A live CP has an unreadable target | Reported by the migration, never guessed. That CP shows "tolerance not set" / no score rather than a wrong one. |
| 2b touches ~12 figure-producing endpoints | Converted together in 2b-1 behind two helpers, with a grep test asserting no formula survives in `app.py`, rather than twelve near-identical commits. |
| The Dashboard and Reports tabs still show the old figure until 2b-2 | They compute in the browser from cached rows; the provisional-scores banner is still up, and it stays up until 2d. |
| The banner comes off before the figures are trusted | Banner removal is in 2d, after the OD-S6 review, not in 2b. |
