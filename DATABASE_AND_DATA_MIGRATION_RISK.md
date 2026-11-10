# Database and Data Migration Risk

As of 2026-11-08. Based on read-only copies of `data/master.db`, `data/logistics.db`, `data/salesmarketing.db`. No database has been modified.

## 1. Existing databases

| File | Tables | Live rows that matter | Schema state |
|---|---|---|---|
| `master.db` | departments, users, masters, audit_log, tab_permissions | 1 department (logistics), 2 users (both master_admin), 24 masters, 123 audit rows, 32 permission rows | Current |
| `logistics.db` | 19 tables (see codebase map) | 38 employees, 2 MPs, 5 CPs, 18 cp_owners, 8 emp_cps, 7 mp_owners, 3 roles, 1 cascade link, 12 locations, 7 sectors, **0 perf** | Current (has `employees.photo`, `perf.entry_date`, `status` columns) |
| `salesmarketing.db` | same 19 | All tables empty | **Stale**: no `employees.photo`, no `perf.entry_date` |
| `admin.db`, `scm.db` | — | Deleted locally, still in git | Orphans; `scm.db` is the code's fallback path when no department is selected |

Note: `master.db.departments` lists only `logistics`, yet `salesmarketing.db` exists with no matching department row. How it was created is not recorded; `get_db()` auto-creates a file for any department code it is asked for, and the audit log shows 5 DEPT_CREATE and 4 DEPT_DELETE events.

## 2. Relationships and keys

| Relationship | How it is stored | Enforced? |
|---|---|---|
| CP → MP | `cps.mp_id` | No FK |
| Owners | `cp_owners`, `emp_cps`, `mp_owners`, `emp_mps` (duplicated pairs) | No FK; live drift: 10 rows only in `cp_owners` |
| Perf → employee | `perf.emp_id` + `perf.emp_code` | No FK; `emp_id` can be blank |
| Perf → CP / MP | `perf.cp_ref`, `perf.mp_ref` (**text refs**) | No FK; breaks on rename or delete |
| Employee → manager | `employees.manager_id` | No FK |
| Cascade | `cascade_links` four ids | No FK; the one live link is fully dangling |
| User → department | `master.users.dept_code` → separate file | Cross-file, no FK possible |

Primary keys are 8-character random text IDs (`uid()`), collision-checked by nothing. Unique constraints exist only on `employees.emp_code`, `departments.code`, `users.username`, `masters(category,value)`.

## 3. Unified database vs per-department files — evaluation

| Criterion | Keep per-department files | Unify into one DB with `dept_id` |
|---|---|---|
| Isolation | Physical; already works (AUTHZ-03 passed) | Must be enforced on every query; one missed filter leaks data |
| Employee transfer (Phase 1 requirement) | Needs cross-file copy; history stays in old file | Single row update of department with effective dates |
| CP move between departments | Cross-file copy | Update `dept_id`, history intact |
| Management cross-department reports | Open N files per request | Single query |
| Migration effort now | Low | High: rewrite `get_db()` and roughly 300 queries |
| Risk with 0 performance records | — | Lowest it will ever be |
| Reversibility | n/a | Export back to per-dept files possible but costly |

**Recommendation for Phase 1: keep per-department files** and add a global person registry in `master.db` (`persons`: global id, emp_code, current dept, history of moves). Transfers become a controlled, audited operation: the employee is deactivated in the source department (history stays there, still reportable) and created in the target department with the same global person id. Re-evaluate unification at the Phase 2 gate, when the aggregation service is designed, because management dashboards are the main beneficiary.

This is a taste decision for the owner (see Phase 0/1 plan, decision list).

## 4. Planned schema changes (Phase 1) and their risk

All changes are additive (new columns, new tables, new indexes) unless stated. SQLite cannot add a foreign key or a UNIQUE column constraint with `ALTER TABLE`; this plan uses **unique indexes** and application-level reference checks for existing tables, and real foreign keys only for new tables.

| Change | Tables | Live-data impact | Risk | Mitigation |
|---|---|---|---|---|
| `schema_migrations` table and runner | every DB | none | Low | Idempotent, numbered; backup before each run |
| Bring stale DBs to current schema | `salesmarketing.db` and any new dept | adds missing columns | Low | Same runner as all DBs |
| Unique index `mps(ref)` WHERE not deleted, `cps(ref)` WHERE not deleted | mps, cps | 2 / 5 refs, verified unique | Low | Pre-check query aborts migration and reports duplicates |
| Soft delete: `deleted_at`, `deleted_by` | mps, cps, employees | none (NULL) | Low | All list queries gain `deleted_at IS NULL` filter — risk of missing a query; covered by tests |
| Stable links on perf: `cp_id`, `mp_id` | perf | 0 rows to backfill (backfill code still written and tested on synthetic rows) | Low now, high later | Do it now while perf is empty |
| `period_key` + unique index `(emp_id, cp_id, period_key)` | perf | 0 rows | Low | Duplicate pre-check; merges are never automatic |
| Version history: `mp_versions`, `cp_versions` | new | seeded with one row per current MP/CP | Low | Written in the same transaction as the edit |
| Effective-dated assignments `cp_assignments`, `mp_assignments` (owner, reviewer, valid_from, valid_to) | new | seeded from `cp_owners` ∪ `emp_cps` (18 distinct pairs) | **Medium** | Union, not intersection; owner must confirm the primary owner per CP (currently 3–4 owners each) |
| `persons` registry | master.db | seeded from 38 logistics employees | Low | emp_code is unique per dept |
| `audit_log` extra columns: `entity`, `old_value`, `new_value`, `reason`, `dept_code` | master.db | 123 old rows get NULLs | Low | Additive |
| `users.must_change_password`, `failed_logins`, `locked_until` | master.db | 2 rows | Low | Additive |
| Drop or rebuild tables | — | **none planned in Phase 1** | — | — |

Old tables `cp_owners`, `emp_cps`, `mp_owners`, `emp_mps` stay and are kept in sync during Phase 1 so the existing UI keeps working; they are retired only after the UI reads the new assignment tables.

## 5. Historical record dependencies

- Every report joins perf to masters by **text ref**. Phase 1 adds id columns and keeps the ref columns as snapshots, so reports keep working while they are switched to ids.
- `perf.target_val` is a snapshot of the parsed target. It is wrong for range targets (D11), but there is no perf data yet, so no history needs repair.
- `audit_log` lives in `master.db`, while data lives in department files. The audit row must carry `dept_code` to be traceable.

## 6. Backup and rollback

| Step | Mechanism |
|---|---|
| Before every migration run | `sqlite3` online backup API copy of each DB to `DATA_DIR/backups/<timestamp>/`, checksum recorded |
| Migration | One transaction per DB per migration; on error, roll back that DB and stop the run |
| Rollback | Restore the timestamped copy (tested restore procedure, Phase 0); migrations are additive, so the old code can still run against a migrated DB |
| Retention | Last 30 backups; owner decides off-machine copy location |

## 7. Data that needs an owner decision

1. Primary owner for each of the 5 live CPs (they currently have 3–4 owners across levels 1–3).
2. Fix or keep the live master-data errors: CP `MGR-CP-1.2.1` target "120 %" (title says "within 120 Days"), MP `MGR-MP-1.2` target "120 Days %", frequencies "Fortnighly" / "Fornightly". The code will not change these silently.
3. Delete the dangling cascade link in `logistics.db`, or keep it marked invalid.
4. Delete or archive orphan `salesmarketing.db`, `admin.db`, `scm.db`.
5. Whether `Master working for claude.xlsx` contains data that must be imported.
