# Audit Finding to Code Mapping

Baseline: *MPCP Application Audit Report* (Claude Docs, 2026-11-07), 22 defects D1–D22.
Re-check on 2026-11-08: code and databases are byte-identical to the audited copies, so **all 22 findings are still present**. None was fixed in the meantime, and none failed to reproduce. Test IDs refer to the audit's executed tests (sandbox copy, Flask test client).

Line numbers are for the current working-tree `app.py` / `index.html`.

## 1. Audit defects

| ID | Pri | Finding | Still present? | Code location | Tables | Depends on |
|---|---|---|---|---|---|---|
| D1 | P0 | Status ignores counts and overrides; missing actual treated as 0 | Yes (CALC-01/02/09/11/12) | `calc_status` 313; `perf_quick` 1334 (status at ~1393, override branch ~1365); `index.html` `qeInlineSave` 2810 sends no `actual_val` | `perf.status` | Scoring policy (Phase 2) for the final rule; Phase 1 only stops silent-C defaults |
| D2 | P0 | No server-side authorisation on business routes | Yes (AUTHZ-01/06/07) | `auth_guard` 238 (session only); 86 routes without `require_role` (3935) | all dept tables | D3 shares the permission service |
| D3 | P0 | dept_admin escalation: create master_admin, reset any password, edit any user | Yes (AUTHZ-04/05) | `users_api` 4018 (role allow-list includes master_admin), `user_api` 4063 (no role cap), `admin_reset_pw` 4894 (no dept check), `admin_edit_user` 4908 (no dept / role check) | `master.users` | — |
| D4 | P0 | FY lock bypassed; locked FY deletable; anyone can toggle | Yes (LOCK-01/02) | Lock checked only in `perf_quick` ~1360 and `import_perf_simple` ~3055. Unchecked: `perf_api` 1299, `perf_record` 2533, `import_perf` 2495, `perf_bulk_delete_fy` 2979; `toggle_lock` 1278 has no role check | `perf`, `perf_cache` | D2 (who may unlock), D8 (which FY a date belongs to) |
| D5 | P0 | Lost updates under concurrent Quick Entry | Yes (CONC-01: 50 of 120 stored) | `perf_quick` read-modify-write ~1400–1430, no transaction, no unique key | `perf` | Unique period key (Phase 1 migration) |
| D6 | P0 | History disconnected: CP hard delete, employee re-import new ID, ref-text keys | Yes (MD-01, IMP-03) | `cp_api` DELETE 1043 (deletes CP first, then perf delete subquery finds nothing); `import_employees` 859 `INSERT OR REPLACE` with new `uid()`; `perf.cp_ref`/`mp_ref` text keys everywhere | `cps`, `employees`, `perf`, ownership tables | Stable IDs migration |
| D7 | P0 | Signing key and DBs committed; default admin password active | Yes (SEC-01) | `init_master_db` ~218 creates `admin` with factory password; `secret.key` handling 42–49; git tracks `data/*` | `master.users` | Phase 0 |
| D8 | P0 | AD→BS month wrong for ~half of dates; FY fallback 2081-82 after Jul 2027 | Yes (CAL tests) | `FY_MAP` ~271, `AD_TO_BS`, `ad_date_to_fy_and_month` 278, used by `fy_from_date`, `perf_quick`, `import_perf_simple`, `bs_today` 2833, `init_db` | `perf.fy/bs_month/quarter` | Verified BS calendar data (decision needed) |
| D9 | P1 | Corrections accumulate; `overwrite` ignored | Yes (CALC-13) | `perf_quick` accumulation block ~1405 | `perf` | Phase 2 submission service (Phase 1 honours explicit overwrite) |
| D10 | P1 | Three compliance formulas | Yes (AGG-01) | `analytics_summary` 2564, `analytics_widget` 3173, `org_tree` 3105, `hod_rollup` 1690, `summary_yoy` 3363 (volume); `employee_trend` 3230, `analytics_by_sector` 3290, `master_summary` 4091 (status share) | — | Phase 2 scoring service |
| D11 | P1 | Target text parsing corrupts ranges / compound targets | Yes (CALC-07/08) | digit-extraction in `perf_quick` ~1385 and `import_perf_simple` ~3065 | `cps.target` | Structured target fields (Phase 2) |
| D12 | P1 | Imports read wrong Actual_Val key; CSV import duplicates | Yes (IMP-01/02) | `import_perf` 2495 reads `actual_val`; `import_perf_simple` lowercases keys then reads `Actual_Val`; `INSERT OR IGNORE` with fresh `uid()` | `perf` | Unique period key; submission service |
| D13 | P1 | New departments get stale schema | Yes (DB-01) | `_init_dept_db` 3957 runs `SCHEMA` only; `init_db` 392 never called (code comment at 1491 confirms) | all dept tables | Migration runner (Phase 1) |
| D14 | P1 | Creator cannot attach CP to existing MP; HOD delegation 500 | Yes (MD-02/03) | `mpcp_publish` ~1555 `(row or {}).get`; `hod_cascade_publish` ~1655 `cp.get(...)` on `sqlite3.Row` | `cps`, `mps`, `cascade_links` | — |
| D15 | P1 | Duplicate MP/CP refs accepted | Yes (MD-04) | `mps_api` 924, `cps_api` 1026 `INSERT OR REPLACE` by id; no unique index | `mps`, `cps` | Phase 1 migration |
| D16 | P1 | Closed CPs accept entries | Yes (MD-06) | `perf_quick`, `perf_api`, imports do not check `cps.status` | `cps.status` | Status column migration (D13) |
| D17 | P1 | No login throttling; weak cookie flags; no CSRF on admin forms | Yes (SEC-02/03) | `login` 3871; no `SESSION_COOKIE_*` config; admin forms 4839–4950 | — | Phase 0/1 |
| D18 | P1 | HF deployment: missing sync script; data dir not persistent unless configured | Partly verifiable | `sync_hf.yml`; `_DATA_DIR` vs `DATA_DIR` 15–55 | — | Phase 0; HF settings unverifiable here |
| D19 | P2 | Location report always empty | Yes (AGG-02) | `analytics_by_location` 3253 queries non-existent `perf.loc`, exception swallowed | — | Phase 2 |
| D20 | P2 | Alphabetical month order; 0% renders grey | Yes (AGG-04) | `analytics_summary` `ORDER BY bs_month`; `index.html` 4423 `pct?` | — | Phase 2 |
| D21 | P2 | MP delete leaves dangling cascade links | Yes (MD-05) | `mp_api` 941 / `mps_bulk_delete` 3001 use non-existent `superior_mp_id`, error swallowed | `cascade_links` | Soft delete (Phase 1) |
| D22 | P2 | CP edits, perf edits, lock toggles not audited | Yes (HIST-01) | No `log_audit` in CP PUT 1043, `perf_*`, `toggle_lock`, imports beyond count | `audit_log` | Phase 1 audit service |

## 2. New defects found in this inspection (not in the audit)

| ID | Pri | Finding | Location |
|---|---|---|---|
| N1 | P0 | 1,109 lines of uncommitted work (MPCP Creator Excel) exist only on this disk; two tracked DBs deleted but not committed | working tree |
| N2 | P1 | No real BS calendar conversion exists anywhere; `/api/bs_today` uses the same wrong mapping | `app.py` 2833, `index.html` (no converter) |
| N3 | P1 | Two Quick Entry save implementations with different payloads (root of D1 on the UI side) | `index.html` 2810 and 3074 |
| N4 | P2 | `qeUpdateFY` defined twice; the second silently replaces the first | `index.html` 3002, 3043 |
| N5 | P1 | Personal and employee data files tracked in git (`HOD PHOTO.jpg`, `MPCP_EMP000513_…xlsx`, `Team_MPCP_Book_…xlsx`) and copied into the Docker image | repo root |
| N6 | P2 | `dashboard_layouts` reads and writes by a free-text `user` parameter; any user can read or overwrite another's layout | `dashboard_layouts` 3320 |
| N7 | P2 | Employee photo upload/delete has no role or ownership check | `employee_photo` 731 |
| N8 | P2 | Flask development server used in production (`app.run`) | line 4991 |
| N9 | P3 | Stale clutter tracked: `BACKUP/`, `files.zip`, stray `✕` file | repo root |
| N10 | P2 | `requirements.txt` unpinned; build is not reproducible | `requirements.txt` |

## 3. Findings that could not be fully verified

- D18: HuggingFace Space persistent-storage and environment settings; whether the Space is the production deployment.
- D7 / N5 exposure: whether `github.com/nnivog/MPCP` is public (no `gh` CLI or credentials here).
- UI behaviour in a real browser and on mobile (audit used code inspection only).

## 4. Dependency order

```
N1 (secure uncommitted work)
  └─ Phase 0: D7, N5, N9, D18 (secrets, data dir, Docker, backup)
       └─ Phase 1a: migration runner (D13) ─► stable IDs + unique keys (D15, D6, D5 key)
            ├─ Phase 1b: permission service (D2, D3, D17, N6, N7)
            ├─ Phase 1c: calendar service (D8, N2) ─► FY lock everywhere (D4)
            ├─ Phase 1d: atomic submission write (D5) + explicit overwrite (part of D9)
            ├─ Phase 1e: soft delete + version history (D6, D21, D16) + audit service (D22)
            └─ Phase 1f: Row.get crashes (D14)
                 └─ Phase 2 (after scoring policy approval): D1, D9, D10, D11, D12, D19, D20, N3, N4
```
