# MPCP Scoring Policy

Status: **APPROVED by the owner on 2026-12-28.** Decisions taken: OD-S1 **(c)** per-CP
tolerance with no default, OD-S2 (a), OD-S3 (a), OD-S4 (a). OD-S5 deferred to Phase 3, OD-S6
pending the migration report. This document is the Policy gate of
`MPCP_CORRECTION_MASTER_PLAN.md` §3; it is now passed and Phase 2 may start.
Date: 2026-12-28. Branch: `main` (MPCP 3.1, migrations master v3 / departments v7).

Every rule below is either **(current)** — what the code does today, carried forward
deliberately — or **(approved)** — decided at the gate. Ground rule 4 forbids inventing any
scoring rule, tolerance, weightage formula or RAG band, so nothing outside this document may
appear in `scoring_service.py`.

## 1. Why this document exists

Scores today are computed in at least nine places with at least two different formulas, and
the C/NC rule has three known defects (D1, D9, D11). Phase 1 stopped the silent corruption
(no more silent C defaults, no more accumulating corrections, one guarded write path) and put
a *provisional scores* banner on every screen that shows a figure. Phase 2 replaces the
scattered arithmetic with one scoring service, one RAG service and one submission validator,
and removes the banner. That service needs a policy to implement.

## 2. What the code does today

| Rule | Where | Behaviour |
|---|---|---|
| Direction | `submission_service.calc_status` | Guessed from the unit string: a unit containing `day`, `hour` or `hr` is lower-is-better; everything else is higher-is-better. |
| Tolerance | `submission_service.calc_status` | Fixed ±5 %: higher-is-better passes at `actual >= target * 0.95`, lower-is-better at `actual <= target * 1.05`. Not configurable, not recorded per CP. |
| Target | `cps.target` (TEXT), `submission_service.parse_target` | Free text (`"15 Days"`, `"95%"`, `"3 Days"`). The numeric value is recovered by keeping the digits and dots, so a range or a compound target is corrupted (D11). |
| Counted rows | `submission_service`, `derivation.values` | A row with `total > 0` uses the record share: C when `compliant / total >= 95 %`. |
| Dataset rows | `derivation.values` (OD-DM5 a) | Same 95 % record share, `actual_val` = the percentage, `target_val` = 95, unit `%`. |
| Weightage | — | Does not exist. Every CP counts equally. |
| Missing month | `perf` | No row at all. Reports count only the rows that exist, so a department that submits nothing scores 100 % (D1). |
| Overachievement | — | Uncapped: `actual / target` is never bounded, and the percentage columns can exceed 100. |
| RAG bands | `index.html`, ~15 inline copies | `>= 95` green, `80–94.99` amber, `< 80` red. Also stated in `MPCP_System_Manual_v3.md` Appendix A. `0 %` renders grey rather than red (D20). |
| Roll-up | `app.py` | Two families: **volume** `SUM(compliant) / SUM(total)` (`analytics_summary`, `analytics_widget`, `org_tree`, `hod_rollup`, `summary_yoy`) and **status share** `COUNT(status='C') / COUNT(*)` (`employee_trend`, `analytics_by_sector`, `master_summary`). The same employee therefore shows two different figures on two screens (D10). |

## 3. The policy

### 3.1 CP definition (structured, replaces free-text target) — **approved as drafted**

Phase 2 adds to `cps`, by migration, with the free-text `target` preserved verbatim for
reference and never parsed again:

| Field | Meaning | Default on migration |
|---|---|---|
| `metric_type` | `percentage`, `count`, `duration`, `ratio` | derived from the unit, listed for owner review |
| `direction` | `higher_better`, `lower_better`, `range` | seeded from the current unit heuristic, then **reviewed per CP by the owner** (OD8) |
| `target_val` | the numeric target | parsed once during migration, reported, not trusted |
| `min_val`, `max_val` | the acceptable band when `direction = range` | NULL |
| `unit` | `%`, `Days`, `Hours`, `Count`, `Nos`, `Trips`, `Tons` | current unit |
| `tolerance_pct` | the slack allowed around the target | **none — left NULL, reported, blocks scoring for that CP (3.2)** |
| `weight` | the CP's share of its MP's score | see 3.4 |

The migration never guesses silently: every CP whose direction or target could not be
determined is written to `migration_report` and listed for the owner, exactly as the Phase 1
backfill does. A CP with an unreviewed direction keeps producing figures but is flagged.

### 3.2 Tolerance — **approved: OD-S1 (c), per-CP only, no default**

Every CP carries its own `tolerance_pct`. There is **no department default and no fallback
value anywhere in the code**: the fixed ±5 % of `calc_status` is deleted, not relocated.

Consequences, which the implementation must honour exactly:

- The migration adds `tolerance_pct REAL` as nullable and writes **every existing CP** to
  `migration_report` with reason `tolerance_unset`. It assigns no value, not even 5 %.
- A CP whose tolerance is unset **produces no score**. The scoring service returns
  `status = 'PENDING_POLICY'` with no `score_pct`, and the UI shows *"tolerance not set — set
  it in Master Setup"* in place of a figure. It is never scored at 0, never scored at 5 %, and
  never shown as grey "no data", because the data is there and only the rule is missing.
- Creating or editing a CP requires a tolerance; the form cannot be saved without one, and the
  API returns `400 tolerance_required` (field `tolerance_pct`).
- **Phase 2 gate item:** no CP in any live department database has an unset tolerance, and the
  dry-run report of §4 item 3 shows the before/after effect of every value the owner chose.

A tolerance of `0` is a valid, explicit choice meaning *the target is the threshold*; it is
stored as `0`, not as NULL, and is not the same thing as unset.

### 3.3 Missing month — **approved: OD-S2 (a)**

A CP that was assigned to an employee for a month with no result recorded. This is the root
of D1: today it simply does not appear, so not submitting raises the score.

- **(a) CHOSEN — excluded from the achievement score, counted as a miss in a separate
  submission-compliance figure.** Both numbers are shown together (`92 % achievement across
  11 of 12 expected submissions`). A month is never silently C and never silently 0.
- (b) Counted as 0 % achievement, i.e. NC. Simple and harsh; a late submission permanently
  scars the month even after it arrives.
- (c) Excluded from both figures. Rejected in this draft: it reproduces D1.

Either way the expected-submission calendar that decides what "expected" means is Phase 3
work; Phase 2 derives expectation from the effective-dated assignment and the CP frequency.

### 3.4 Weightage — **approved: OD-S3 (a)**

No weights exist today. The Phase 2 gate requires "weight validation works".

- **(a) CHOSEN — per-CP `weight`, equal by default, validated to sum to 100 within each MP.**
  The default reproduces today's equal treatment exactly, so approving the policy changes no
  figure until someone sets a weight. A sum other than 100 is a validation error on save,
  named in the UI, never silently normalised.

  *Wording corrected 2026-12-29, during 2b, not a new decision.* The draft said "within each
  (employee, MP, FY)". A weight lives on the CP — 3.1 calls it "the CP's share of its MP's
  score" — so it cannot differ per employee, and the two sentences contradicted each other.
  The scope is the MP. Where employees own different subsets of an MP's CPs, each person is
  scored on the weighted mean of the CPs they actually own: employee A owning only CP-1 (50)
  and CP-2 (30) scores `(CP1×50 + CP2×30) / 80`. Dividing by the weights actually present is
  the weighted mean, not the auto-normalising that (c) rejects — (c) is about rescaling
  *configured* weights so a forgotten CP still looks like a valid setup. If per-person
  weighting is wanted instead, it belongs on `cp_assignments`, needs its own migration and UI,
  and is a new decision rather than this one.
- (b) Equal weights only; no weight field. Less to build, but the gate item disappears and an
  important CP cannot be made to matter more than a trivial one.
- (c) Weights normalised automatically to whatever they sum to. Rejected in this draft: it
  hides data-entry mistakes behind plausible-looking scores.

### 3.5 Overachievement — **approved as drafted**

- An achievement above the target is **recorded in full** and **capped at 100 % when it feeds
  a roll-up**. Both values are stored: `achievement_pct` (uncapped, the honest figure) and
  `score_pct` (capped, what aggregates).
- Rationale: without a cap, one CP at 300 % hides three CPs at 0 %, which is the failure the
  improvement loop in Phase 4 exists to catch. The uncapped figure stays visible so genuine
  outperformance is not erased.

### 3.6 RAG bands — **current, carried forward**

| Band | Range | Meaning |
|---|---|---|
| Green | `score_pct >= 95` | On target |
| Amber | `80 <= score_pct < 95` | Needs attention |
| Red | `score_pct < 80` | Critical |
| Grey | no expected submission | Not applicable — never shown for a missed submission |

A submitted result whose CP has no tolerance yet is **not** grey and **not** a score: it shows
the *"tolerance not set"* notice of 3.2, and it counts as submitted in the submission figure,
because the missing rule is the policy's gap and not the employee's.

These are today's thresholds and the manual's. Phase 2 changes only where they live: one
`rag_service`, replacing the ~15 inline copies in `index.html`, which also fixes D20 (`0 %`
currently renders grey, i.e. as "no data", instead of red).

### 3.7 Roll-up and aggregation — **approved: OD-S4 (a), weighted mean**

The one change that moves the most numbers. Today's two formulas both ignore weights.

- **(a) CHOSEN — weighted mean of per-CP `score_pct`.** CP → MP → employee →
  department → organisation, each level the weighted mean of the level below. It is the only
  roll-up that respects 3.4; it gives one figure per entity on every screen, which is the
  Phase 2 gate; and a high-volume CP can no longer drown a low-volume one.
- (b) Volume-weighted `SUM(compliant) / SUM(total)`, today's majority formula. Keeps dashboard
  figures stable, but a CP with 10,000 records decides the department's score by itself and
  weights cannot apply.
- (c) Unweighted status share `COUNT(C) / COUNT(*)`, today's minority formula. Simplest to
  explain, discards both volume and weight.

Whichever is chosen, it is implemented **once** in `services/scoring_service.py`, and every
report, export, dashboard and widget reads it. A second formula anywhere is a defect.

### 3.8 Reviewer and approver per department — **deferred, OD-S5**

The master plan lists this with the scoring questions, but nothing in Phase 2 consumes it —
the review workflow is Phase 3. Recorded here so it is not lost: who reviews and who approves
a submission, per department, is needed before Phase 3 starts, not before Phase 2.

## 4. What approving this document causes

1. `services/scoring_service.py` is created and is the only place a figure is computed;
   `calc_status` and `parse_target` are deleted, as are the ~15 inline RAG copies in
   `index.html` and both roll-up families in `app.py`. The RAG bands live in that same module
   as two constants and one `rag()` function — a separate `rag_service.py` for one function
   would be an abstraction nothing asks for.
2. A migration adds the structured CP fields of 3.1 and reports every CP it could not resolve.
3. `perf` gains `achievement_pct` and `score_pct`; existing rows are recomputed by the new
   service on a dry run first, with the before/after difference reported to the owner **before**
   anything is written. No score silently changes.
4. The provisional-scores banner (Phase 1 step 1.12) is removed.
5. **Nothing else on any screen may present itself as an entity's figure.** Recorded during
   2b-2, not a new rule: the MP master carries owner-typed `kpi_c` / `kpi_nc` / `kpi_total`
   counts, from which `enrich_mp` derived a percentage shown as an MP's headline number while
   the scored figure sat beneath it as a footnote. The typed counts are kept and still
   editable — they are master data, and ground rule 5 does not let the code reinterpret them —
   but no percentage is derived from them. An MP's figure is the scored one.
6. D1, D9, D10, D11, D12, D19, D20, N3 and N4 close, each with the regression test that
   reproduced it.

## 5. Owner decisions

| ID | Decision | Draft recommendation | **Owner's decision (2026-12-28)** |
|---|---|---|---|
| OD-S1 | Tolerance (3.2) | (a) 5 % default, per-CP override | **(c) per-CP only, no default — no fallback value in code** |
| OD-S2 | Missing month (3.3) | (a) excluded, counted as a miss | **(a) accepted** |
| OD-S3 | Weightage (3.4) | (a) per-CP weight, must sum to 100 | **(a) accepted** |
| OD-S4 | Roll-up formula (3.7) | (a) weighted mean of per-CP score | **(a) accepted** |
| OD-S5 | Reviewer and approver per department (3.8) | Deferred to Phase 3 | **Deferred** |
| OD-S6 | Direction and target of every live CP (3.1) | Owner reviews the migration report | **Open — report due at checkpoint 2a** |
| OD-S7 | Dataset-fed CPs (OD-DM5 a) | (a) the CP's own rule scores the record share | **Open — raised during 2c, due with the 2d dry run** |
| OD-S8 | What a C/NC/NA override moves | (a) the stored status only | **Open — raised during 2c; the override is now recorded (m0009), so either option is implementable** |
| OD-S9 | The actual of an accumulated month | (a) needs a decision; no rule was ever chosen | **Open — raised during 2c** |

### OD-S7 — which rule governs a CP that a dataset fills

`derivation.values()` implements OD-DM5 (a): a dataset-derived month gets
`actual_val` = the share of counted records that were compliant, `target_val` = 95, and a
status from that same 95 % share. Since 2b every **reported** figure is recomputed from the
CP's own direction, target and tolerance, so for a dataset-fed CP the stored status and the
reported figure can now disagree. Nothing in §3 decided this, so the code was left alone.

- **(a) Recommended — the CP's own rule wins.** The record share stays as the *measurement*
  (that part of OD-DM5 is a measurement rule, not a scoring rule) and is scored against the
  CP's target, direction and tolerance like any other actual. `derivation` stops writing
  `status` and `target_val = 95`.
- **(b)** A dataset-fed CP keeps the flat 95 % rule and is exempt from §3. Then two scoring
  rules exist by design, and a CP's figure depends on how it is filled.

### OD-S8 — what a C/NC/NA override is allowed to move

A `dept_admin` can override a result's status through *Correct total (replace)*. Before 2b the
status-share roll-ups read `perf.status`, so an override moved those figures. Since 2b every
figure is recomputed from the actual, so **an override now changes the stored status and no
report figure at all**. This is a behaviour change 2b introduced; it was not decided.

- **(a) Recommended — the stored status only.** An override records a human judgement beside a
  measurement that stays as measured, and the audit log carries the reason.
- **(b)** An override forces the figure too (C → 100 %, NC → 0 %, NA → excluded).

**The data half is fixed, whichever is chosen.** `perf.status_override` (m0009) records the
value a person set, so an override is no longer indistinguishable from a status the old formula
left behind: `tools/rescore.py` keeps an overridden verdict and rewrites only computed ones, and
the raw-entries screen marks it with ✎. Rows written **before** m0009 carry no marker — nothing
in the audit log distinguishes a replace that set a status from one that did not, so that
history cannot be recovered — and the dry run lists them for the owner to read rather than
assuming they were stale. Deciding (a) or (b) is now a change to the roll-up only.

### OD-S9 — the actual of a month that is filed more than once

`mode = 'add'` accumulates counts into the month, and carries `actual_val` forward as
`max(new, existing)`. No decision ever chose `max`: for a CP filed daily it means one good day
sets the month. The counts accumulate correctly; only the actual is unresolved. Options are the
latest value, the mean, the count-weighted mean, or requiring one actual per month. Until it is
decided the code keeps `max`, which is what it has always done.
