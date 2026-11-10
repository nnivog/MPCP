<!-- /autoplan restore point: "D:\\ClaudeCode\\MPCP\\.gstack\\tmp\\autoplan\\main-autoplan-restore-20261108-140610.md" -->
# Phase 0 and Phase 1 Implementation Plan — MPCP

Status: **DRAFT — awaiting owner approval. No source code or database will change before approval.**
Inputs: `CURRENT_CODEBASE_MAP.md`, `AUDIT_FINDING_TO_CODE_MAPPING.md`, `DATABASE_AND_DATA_MIGRATION_RISK.md`, `MPCP_CORRECTION_MASTER_PLAN.md`.

## Implementation plan

### Scope

Phase 0 secures credentials, data and deployment. Phase 1 makes the data trustworthy: stable identities, protected history, enforced permissions, a verified Nepali calendar, an FY lock on every write path and race-free submissions. Scoring rules (D1 rule, D9 full semantics, D10, D11, D12) stay in Phase 2 because they need the owner-approved scoring policy.

**Running in parallel with Phase 1 (owner time, no engineering):** `MPCP_SCORING_POLICY.md` is drafted at the start of Phase 1 for owner sign-off before checkpoint 1b. If the approved policy changes period semantics (for example weekly results), the 1.2 `period_key` format is revisited before 1b merges, so `perf` is not migrated twice.

**Why SQLite stays.** The data volume is 1 live department, 38 employees and 0 perf rows, and there are 2 users. SQLite with one worker is adequate at this size. Moving to Postgres is costed at the Phase 2 gate together with OD4, while data is still small.

**Adoption measure (tracked, not a gate):** after checkpoint 1a, at least one department records a real month in the app instead of Excel.

Defects closed here: N1, D7, N5, N9, N10, D13, D18 (Phase 0); D2, D3, D4, D5, D6, D8, D14, D15, D16, D17, D21, D22, N2, N6, N7 (Phase 1); D1 and D9 are partially contained.

### Phase 0 — Secure (6–8 days; includes the migration runner core, the named-column INSERT conversion (0.5c) and porting 48 regression tests)

**0.1 Preserve uncommitted work (N1).** `origin/main` is 2 commits ahead of local `main` (`546d221`, `17a9dc7`: an `index.html` combobox fix uploaded via GitHub). The local working `index.html` already contains that fix. Steps:
1. Create branch `fix/phase-0-1` from local `main`.
2. Commit the current `app.py` and `index.html` exactly as they are ("snapshot: MPCP Creator Excel work before corrections"). Do not commit the database changes.
3. Run `git diff --stat 70d212a origin/main` to list every file the remote commits changed (today only `index.html`). Merge `origin/main`. Resolve `index.html` in favour of the local version, only after a per-hunk check proves every remote hunk is already present locally. The check: `git diff 70d212a origin/main -- index.html > remote.patch`, then `git apply --reverse --check remote.patch` against the local file. It succeeds only if every remote hunk is present. If any hunk is missing, stop and show it to the owner; do not merge. The check can also fail falsely when a local edit touched a hunk's context lines. Stopping in that case is safe, and the owner reviews it by hand.

Leave `stash@{0}` (old DB binaries) untouched. Nothing is pushed.

**0.2 Off-repo backup.** Copy everything to `D:\ClaudeCode\MPCP_backups\<timestamp>\` with SHA-256 checksums, before 0.3 or 0.4 runs:
- `data/*.db` from disk (SQLite online backup API) and `data/secret.key`.
- `data/admin.db` and `data/scm.db`, which exist only in git `HEAD` (deleted on disk), via `git cat-file blob HEAD:data/<name>`.
- The two DB files inside `stash@{0}`, via `git cat-file blob stash@{0}:data/<name>`.

Run the extraction from Git Bash with binary-safe redirection, never PowerShell 5.1, whose `>` re-encodes output and would corrupt the only copies. Each extracted file's SHA-256 must equal the SHA-256 of the `git cat-file` output.

Verify each DB copy opens and passes `PRAGMA integrity_check`. Whether `admin.db` and `scm.db` are obsolete is owner decision OD10. They are preserved either way.

**0.3 Stop tracking secrets and personal files (D7, N5, N9).** Add `.gitignore` and run `git rm --cached` (files stay on disk) for:
- **Untrack:** `data/` (all), `HOD PHOTO.jpg`, `MPCP_EMP000513_Govinda_Upadhyay_20260511.xlsx`, `Team_MPCP_Book_2082-83_20260511.xlsx`, `Compiled_MPCP_Upload.xlsx`, `BACKUP/`, `files.zip`, `✕`.
- **Ignore, never tracked:** `Master working for claude.xlsx`, `backups/`, `.gstack/`, `__pycache__/`, `*.db`, `*.key`.
- **Keep tracked** (templates and samples served by `/api/samples`): `Sample_CheckingPoints.xlsx`, `Sample_Employees.xlsx`, `Sample_ManagingPoints.xlsx`, `Sample_Performance.csv`, `sample_portfolio_import.csv`, `MPCP_Perf_Template.csv`, `MPCP_Upload_Template_BLANK.xlsx`.

If the owner says `Compiled_MPCP_Upload.xlsx` holds no real employee data (OD10), it moves to "keep tracked".

**0.4 History purge (owner decision OD2).** If approved, run `git filter-repo` on a **fresh mirror clone**, not this working repo, to remove `data/`, `secret.key` and personal files from all history, then force-push `main` from the mirror. The HuggingFace Space repository has its own git history containing the same files, so it is purged the same way or the Space is recreated (also OD2). The local `stash@{0}` content was already exported in 0.2. Order: the purge runs right after 0.2 (backup) and before 0.3. The working repo is then re-cloned, `fix/phase-0-1` is recreated from the purged `main`, and the 0.1 snapshot is re-applied, followed by 0.3 on the new base. No rebase of an untrack commit is needed. The old stash is dropped only after its export is verified. This is destructive and outward-facing. It is only done after explicit approval and after the owner confirms no other clones need preserving. If not approved, the key rotation in 0.5 still makes the leaked key useless.

**0.5 One configuration source (D18, D17 part).** New `config.py`:
- `DATA_DIR` = `MPCP_DATA_DIR`, else `./data` for local runs. Inside a container (detected by `/.dockerenv` or `SPACE_ID`), `MPCP_DATA_DIR` is required and startup refuses without it. The Dockerfile's `mkdir -p /data` means "/data exists" is no proof of persistence. Remove `_DATA_DIR`, `_DB_MAP` and the boot seed copy. All paths derive from `DATA_DIR`.
- **Persistence check:** at first initialisation the app writes `DATA_DIR/.persist-sentinel` with a random id and timestamp. `/api/health` returns `persistent: true|false|unknown`. The value is false when the sentinel was created after the current process started while the DBs already contained data. It also echoes `remote_addr` and the `X-Forwarded-For` chain, so the real HF proxy depth for `MPCP_TRUSTED_PROXIES` is measured, not assumed.
- **Remove the `scm.db` fallback** (`DB`, app.py:56, used by `get_db` at 298–310). Unauthenticated requests never open a DB. A master_admin with no department selected gets HTTP 400 "select a department" instead of a silently created `scm.db`.
- `SECRET_KEY` from the environment; otherwise generated once into `DATA_DIR/secret.key` (outside the repo once `DATA_DIR` is configured). The current key is **rotated**, so existing sessions end.
- Cookies: `HttpOnly`; `SameSite` from `MPCP_COOKIE_SAMESITE`; `Secure` when `MPCP_SECURE_COOKIES=1`; lifetime from `MPCP_SESSION_HOURS` (default 12, OD9).
  - Locally the default is `Lax`.
  - On HF the Space runs inside a cross-site iframe on `huggingface.co`, where Lax cookies are not sent and login would loop. HF therefore uses `SameSite=None; Secure` (OD3, recommended).
  - Because cross-site cookies are then sent, CSRF protection for **every** mutating request (JSON and forms) is a synchronizer token: the server issues it per session, `apiFetch()` sends it as `X-CSRF-Token`, and the server rejects a missing or wrong token with 403 `csrf_failed`. The `X-Requested-With` header stays as defence in depth.

**0.5b Migration runner core (D13).** Phase 0 needs schema changes, so the runner is built here (it was previously 1.1). Its full specification is in 1.1. Phase 0 ships the runner and these migrations:
- **0001:** the current full schema baseline. It is idempotent: `CREATE TABLE IF NOT EXISTS` for every table, plus `ALTER TABLE ADD COLUMN` only for columns missing in that DB. This is what brings `salesmarketing.db` current. On an already-current DB it changes nothing and is recorded as applied.
- **0002:** `users.must_change_password`, `users.failed_logins`, `users.locked_until`, plus a `login_attempts` table for unknown usernames.

Each migration declares `target = master` or `target = department`. `schema_migrations` is tracked separately in each DB file, so master and department migrations share one numbering without conflict. Phase 1 adds later migrations to the same runner.

**0.5c SQLite correctness** (Phase 0, before any migration adds a column):
- **Named-column INSERTs everywhere.** Every positional `INSERT … VALUES(?,…)` is converted to a named-column INSERT. app.py has about 30 such sites, among them `users` (223, 4049, 4859), `perf_cache` (491, 499, 1261), `employees` (522, 703, 904), `perf` (663), `departments` (3983) and `cascade_links` (1205, 1677, 2698, 2826). Index-based row reads (`row[n]`) on altered tables are converted to name access. A test fails on any `INSERT … INTO <table> VALUES` without a column list.
- **Explicit transactions in the runner.** Connections open with `isolation_level=None`. Each migration runs as an explicit `BEGIN IMMEDIATE` … `COMMIT`, statement by statement. `executescript()` is never used inside a migration, because it commits implicitly. `PRAGMA` and `ATTACH` statements run before `BEGIN`. A test injects a failure into a migration's second statement and asserts the DB checksum and `schema_migrations` are unchanged.
- **Schema identity by name.** After 0001, the runner compares each DB's tables and column sets by name against the canonical schema, ignoring column order (legacy `_migrate` ALTERs left order differing between files). `migrate.py --dry-run` prints the per-DB diff, and the gate requires an empty diff.
- **One `get_master_conn`.** The duplicate definition (app.py:60 and 3952) is removed.
- **Threading model, stated.** `app.run` serves requests on threads inside the single process. Every request opens its own connections, and no connection object is shared or cached across threads. The app-lifetime lock connection (0.9) is opened once at startup and never used by request handlers. CONC-01 and the idempotency tests use real threads with separate connections against a running server, not the single-threaded test client.

**0.6 No factory password (D7).** Migration 0002 adds `users.must_change_password`. Fresh install creates `admin` only when `MPCP_ADMIN_INITIAL_PASSWORD` is set, with `must_change_password=1`; otherwise no admin is created and startup prints how to create one. On startup, any existing user whose stored hash matches the documented factory password is flagged `must_change_password=1`. A flagged user can only reach the change-password page until it is changed. Both live master_admin accounts are flagged regardless of whether their hash matches, because the key and hashes were committed. Passwords are never printed.

**0.7 Docker and dependencies (N10, D7).** Add `.dockerignore` mirroring `.gitignore` plus `.git`, `tests/`, `*.md` except README. Pin `requirements.txt` to the versions installed now: Flask 3.1.3, openpyxl 3.1.5 and Werkzeug 3.1.6. The 0.8 workflow pins `huggingface_hub==1.18.0`. Dev-only `requirements-dev.txt` with `pytest`.

**0.8 HuggingFace sync (D18, OD3).** Replace the call to the missing `sync_to_hf.py` with an inline `huggingface_hub.upload_folder` step that honours the same ignore patterns. The workflow is not triggered on this branch. The owner confirms in the Space settings that persistent storage is on and sets `MPCP_DATA_DIR=/data`, `SECRET_KEY` and `MPCP_SECURE_COOKIES=1` as Space secrets.

**HF data cutover**, before the first sync without `data/`. Today the Space may run on the `data/` copied into the image (app.py:51), so removing it from the image could boot the Space empty. Steps:
1. Download or record the live Space's current DB contents. Use the existing app's exports if shell access is unavailable.
2. Deploy the new image with `MPCP_DATA_DIR=/data`.
3. If `/data` is empty, stage the current DBs through `restore-stage` (0.9).
4. Gate: `/api/health` row counts per table match the pre-cutover counts.

The cutover is not done without the owner present (OD3).

**0.9 Backup and restore (acceptance).** `tools/backup.py` (online backup of `master.db` and every department DB, checksum manifest, keep 30 routine backups; pre-migration and pre-restore backups are pinned and do not count towards the 30) and `tools/restore.py` (verifies checksums, saves a pre-restore copy, restores). Restore requires the app to be stopped. The app holds an exclusive SQLite lock on `DATA_DIR/.app.lock.db` for its lifetime (stdlib only, the same on Windows and Linux, released automatically if the process dies). `restore.py` tries that lock with no wait; if it is held, it exits 1 with `app_running` and the fix "stop the app, then re-run". CLI: `restore.py --list` and `restore.py <backup-id> [--dry-run] [--yes]`. A master-admin-only `POST /api/admin/backup` triggers the same code. Test: back up, change data, restore, compare row counts and checksums.

**Restore on HF**, where the app cannot be stopped from outside: a master_admin uploads or selects a backup through `POST /api/admin/restore-stage`, which verifies checksums and writes it to `DATA_DIR/restore-pending/`. On the next start, before the app serves requests, it detects that folder and saves a pre-restore copy. It then restores into temporary files and runs `PRAGMA integrity_check` on each. It deletes or verifies the absence of every target's `-journal`, `-wal` and `-shm` file, because a stale hot journal would roll back into the restored file. It then renames all DBs into place as one all-or-nothing set and removes the folder. If any rename or check fails, every rename already done is reversed from the pre-restore copies. The folder then moves to `restore-failed-<ts>/` with an `error.txt`. A test injects a failure on the 2nd of 3 renames and asserts all DBs equal their pre-restore checksums. `/api/health` and the Backups panel then show `restore_failed` with the reason. A failed restore is never retried silently on the next boot. The steps are written into `MPCP_DEPLOYMENT_GUIDE.md`.

**0.10 Test harness.** `tests/` with pytest. Fixtures build fresh databases in a temp `DATA_DIR` through the migration runner and seed **synthetic** data (no live personal data in the repo). Step 0.5b lands before the port, so the snapshot code runs against runner-built DBs. The 48 audit tests are ported as regression tests, and each is first run against the unfixed code to confirm it fails. Each test carries the phase that fixes it. Tests for later phases are marked `xfail(strict=True)` with a reason naming that phase, so an unexpected pass is also flagged. At the Phase 0 gate, the SEC-01 factory-password test and the DB-01 new-department employee test (fixed by 0.5b) must pass.

**0.11 Health endpoint.** `GET /api/health` (master_admin only) reports: the resolved `DATA_DIR` and the persistence sentinel's id and age (0.5), which show whether the directory survived a restart; per-table row counts per DB (used by the HF cutover gate); the migration version of each DB; the age of the last backup; and the secret-key source (environment or file, never the value). The Phase 0 gate uses it to verify HF persistence after a Space restart.

**0.12 Phase 0 user-facing screens** (ship with Phase 0, because every user meets them on deploy day):
- **Forced password change.** One page with:
  - the copy "Your password must be changed before you continue (security update)";
  - the password rules shown inline (minimum 10 characters, not the username);
  - server errors (mismatch, rule failure) rendered next to the field.

  On success it redirects to `/`. Every API call from a flagged user returns JSON 403 `{code:"password_change_required"}`, which `apiFetch()` turns into a redirect to `/change_password`.
- **Login copy.**
  - Failure: "Invalid username or password".
  - Once locked: "Too many attempts. Try again in N minutes, or ask an administrator."
  - Unknown usernames get the same messages, so the page does not reveal which usernames exist.
- **Admin panel locks.** A "Locked until" column with a "Clear lock" button that asks for confirmation.
- **One-time release note**, shown after the password change: "Security update: passwords reset, department must be selected, scores marked provisional."
- **Department picker for master_admin.** Shown as the landing state when no department is selected (the `{code:"dept_required"}` 400 opens it). With no departments it points to "Create department". The selected department shows as a badge in the header. Switching department reloads all data.

**0.13 Developer and operator contract** (Phase 0):
- **README quickstart**, copy-paste and tested at the Phase 0 gate on a fresh clone:
  1. `pip install -r requirements.txt -r requirements-dev.txt`
  2. `python tools/create_admin.py --username admin --password-stdin`
  3. `python tools/seed_demo.py` (the two synthetic test departments)
  4. `python app.py`
  5. `pytest`

  Target: a logged-in local app with demo data in under 5 minutes.
- **`tools/create_admin.py`**: non-interactive, reads the password from stdin, and sets `must_change_password=1`. With no admin, startup prints that exact command and exits 1 (`no_admin`). `MPCP_ALLOW_NO_ADMIN=1` overrides this.
- **`tools/seed_demo.py --data-dir <dir>`** reuses the test fixtures. It refuses to run against a `DATA_DIR` that already holds data.
- **Shared CLI contract** for every `tools/*.py` script (backup, restore, migrate, unlock_user, create_admin, seed_demo), built on one argparse base:
  - `--data-dir` (default from `config.py`), `--help` and `--json`;
  - exit 0 on success, 1 on operational failure, 2 on usage error; errors go to stderr;
  - destructive actions need `--yes` and never prompt when stdin is not a TTY, failing fast with exit 2 and naming the flag.
- **Configuration.** `config.py` reads every setting from the environment, and the README lists them in one table (name, default, local value, HF value, effect), with a `.env.example`:
  - `MPCP_DATA_DIR`, `MPCP_SECRET_KEY` (falls back to `SECRET_KEY`), `MPCP_SECURE_COOKIES`, `MPCP_SESSION_HOURS`, `MPCP_ADMIN_INITIAL_PASSWORD`;
  - `MPCP_TRUSTED_PROXIES`: the number of trusted proxy hops, 0 locally and 1 on HF;
  - `MPCP_COOKIE_SAMESITE` (`Lax` locally, `None` on HF), `MPCP_LOGIN_IP_MAX_ATTEMPTS` (50);
  - `MPCP_LOGIN_MAX_ATTEMPTS` (5), `MPCP_LOGIN_LOCK_MINUTES` (15), `MPCP_BUSY_TIMEOUT_MS` (5000), `MPCP_BACKUP_KEEP` (30), `MPCP_RESTORE_MAX_MB` (50), `MPCP_AUTO_MIGRATE` (1).
- **Startup failures** print a code, the context, the exact fix command and a log path, then exit 1:
  - `config_missing_data_dir` names `MPCP_DATA_DIR=/data`;
  - `migration_failed` names the migration id, DB path, SQL error, the DBs already migrated, the pre-migration backup id and `DATA_DIR/logs/migrate-<ts>.log`;
  - `duplicates_found` names `DATA_DIR/reports/duplicates-<db>.csv` and the fix "resolve per OD11, then run `migrate.py --dry-run`";
  - `backup_failed` names the path and free disk space, and nothing is migrated.
- **Docs:**
  - `docs/errors.md` has one heading per error code, and the code-catalogue test checks each code has an entry;
  - `MPCP_DEPLOYMENT_GUIDE.md` has a runbook with exact commands (backup, restore local and HF-staged, dry-run migration, unlock user, create admin, HF cutover, where to read HF Space logs);
  - the CSV report columns and the role → capability matrix are documented;
  - `MPCP_TEST_RESULTS.md` is generated from `pytest --junitxml` plus the browser-check checklist.

**Phase 0 gate:** no user can log in with the factory password; `git ls-files` shows no `.db`, `.key` or personal file; `.dockerignore` excludes them (verified with `docker build` if Docker is available, else by listing the build context); app restarted twice on the same `MPCP_DATA_DIR` keeps data; backup → change → restore test passes; restore-stage rejects a non-SQLite file, a file over 50 MB and a checksum mismatch; SEC-01 and DB-01 pass; the README quickstart runs on a fresh clone in under 5 minutes on Windows and Linux; every tool returns the documented exit codes and never blocks with stdin closed; browser check of the deploy-day path (logged out by key rotation → login → forced password change → release note → department picker for master_admin) and of the lockout copy. If OD3 confirms HF is production: `/api/health` after an HF Space restart shows `persistent: true` with data intact; login works both through the `huggingface.co/spaces/...` page and through the direct `*.hf.space` URL; and the measured proxy depth matches `MPCP_TRUSTED_PROXIES`. The 0.2 backups' SHA-256 values match the git blobs.

### Phase 1 — Integrity (4–5 weeks, re-estimated after the Eng review)

**1.1 Migration runner (D13).** `database/migrations/` with numbered Python migrations and a `schema_migrations` table in every DB. *(Built in Phase 0 step 0.5b.)* The runner runs at startup on `master.db` and every department DB, and on department creation. It takes a backup (0.9) first, **only when at least one migration is pending**, so restarts do not rotate out manual backups. It holds an exclusive SQLite lock on `DATA_DIR/.migrate.lock.db`, so two processes cannot migrate at once. Acquisition waits at most 30 s, then exits 1 with `migrate_lock_held` and the fix "stop the other process". The lock is released automatically if its holder dies, so stale locks cannot exist. With `MPCP_AUTO_MIGRATE=0`, startup refuses while migrations are pending, lists them and names `migrate.py --apply`. `migrate.py --apply` also tries the app lock (0.9) and refuses with `app_running` while the app holds it. There are no down-migrations; rollback means restoring the pre-migration backup. The app is documented as single-worker until the WSGI change (N8). The runner asserts each DB is not in WAL mode (the default rollback journal is kept), which the cross-file transaction in 1.5 relies on. Each migration runs in one transaction per DB; on error that DB rolls back and startup stops with a clear message. Migration 0001 is the current full schema, including everything in the never-called `init_db()` plus `entry_date` and `status`, so `salesmarketing.db` and new departments become current. `init_db()` and the ad-hoc `_ensure_mpcp_status_columns` are retired. `tools/migrate.py --dry-run <copy-dir>` runs every pending migration against copies of the databases and reports per-DB changes and duplicate pre-check results without touching the originals.

**1.2 Keys and stable links (D15, D6, D5 prerequisite).** Migration 0003, each step preceded by a duplicate pre-check that aborts and reports instead of merging:
- `deleted_at`, `deleted_by` on `mps`, `cps`, `employees`. `employees` is rebuilt because its table-level `UNIQUE` on `emp_code` (app.py:328) cannot become partial any other way. The rebuild follows SQLite's documented 12-step procedure, with ids preserved:
  1. Turn foreign keys off before `BEGIN`.
  2. Create `employees_new` with explicit columns and copy the rows with explicit column lists.
  3. Capture and recreate every index and trigger.
  4. Drop the old table and rename `employees_new`.
  5. Before commit, assert equal row counts and an equal id-set checksum. The new partial unique index on `emp_code` applies where `deleted_at IS NULL`, so a soft-deleted or transferred-out code can be reused and a transfer back succeeds.
- `perf.emp_id` and `perf.cp_id` values of `''` (the current default, app.py:356) become NULL. `write_result()` never writes `''`.
- **Duplicate pre-check outcome.** `tools/migrate.py --dry-run` is run on copies of every live DB before deploy. Production data may exist only on HF, so the 1a gate's dry run must use a backup taken from production. Either the owner fetches it through an owner-only, audited `GET /api/admin/backup/<id>/download` (master_admin, the one sanctioned download), or `POST /api/admin/migrate-dry-run` runs the dry run server-side and writes the CSV reports to `DATA_DIR/reports/`. Zero duplicates is a precondition of the 1a gate. Any duplicate found goes to the owner (OD11) and is resolved by hand before deploy, never merged automatically. If a duplicate still reaches startup, the runner stops that DB's migration, logs the duplicate rows, and the app refuses to start.
- Unique partial indexes on `mps(ref)` and `cps(ref)` where `deleted_at IS NULL`.
- `perf.cp_id`, `perf.mp_id` and `perf.period_key`, plus a unique index on `(emp_id, cp_id, period_key)`.
- **Period key.** In Phase 1 every frequency (Daily, Weekly, Fortnightly, Monthly, Quarterly) rolls up to the BS month **of the entry date**, as today. Writes without a date (`perf_api` POST, `import_perf`, `import_perf_simple` rows lacking a date) use the submitted fy and bs_month after validating them. When both a date and fy/bs_month are sent and disagree, the write is rejected with HTTP 400. Key format: `period_key = "<FY>/M<nn>"` with nn = 01 (Shrawan) … 12 (Ashadh). Finer keys (`"<FY>/W<nn>"` and so on) arrive with the Phase 3 expected-submission calendar under the same unique index.
- **Backfill rules.** Stored `fy` and `bs_month` are kept exactly as recorded and never silently recomputed. Rows with an `entry_date` whose verified BS month (1.7) differs from the stored month are listed in a `migration_report` table for an owner decision. Rows whose `cp_ref` or `emp_code` does not resolve keep `cp_id`/`emp_id` NULL (allowed by the unique index) and are also listed there. Every department DB is checked; none is assumed empty.
- Ref columns on `perf` stay as display snapshots.

**1.3 History-safe deletes and imports (D6, D21, D16).**
- **Department delete** (`department_api` DELETE, app.py:3991) no longer removes the department DB file or its users. It deactivates the department (`active = 0`) and its users. Physical removal is allowed only for a department with zero perf rows, by master_admin, with a typed confirmation and a backup taken in the same request.
- **Whole-FY deletes:** `perf_bulk_delete_fy` (app.py:2979), `clear_cache` (1267) and `delete_cache` (1288) all delete a whole FY. All three follow the 1.8 whole-FY rule: `fy.delete`, an unlocked FY, a typed confirmation, a backup in the same request and an audit row.
- **CP delete stops cascading to perf.** The `DELETE FROM perf WHERE cp_ref=…` line in `cp_api` (app.py:1050) is removed.
- **Row-level perf deletes** (`perf_record` DELETE, `perf_bulk_delete`) require capability `perf.delete` (granted to master_admin and dept_admin by default) on top of the FY lock check. Each deleted row's full values are written to the audit log.
- **Every delete path becomes a soft delete:** `mp_api` DELETE, `mps_bulk_delete`, `cp_api` DELETE, `cps_bulk_delete`, `employee_api` DELETE and `employees_bulk_delete`. Hard delete is allowed only for an item with no performance history, by master_admin, and is audited. Soft-deleted items disappear from entry and master lists but stay resolvable in reports.
- Closed or soft-deleted CPs reject new submissions.
- **No more `INSERT OR REPLACE` on mps, cps or employees.** Once refs are unique, REPLACE would silently delete the conflicting row. All 8 call sites (app.py lines 703, 904, 933, 997, 1035, 1088, 1541, 1564: create, Excel imports, employee import, Creator publish) become an explicit insert or update by id. A duplicate ref or emp_code is rejected with HTTP 409, or reported per row in imports.
- Employee import updates the existing row on `emp_code`, keeping its id and assignments.
- MP delete (single and bulk) no longer touches the non-existent `superior_mp_id` column; cascade links referencing a soft-deleted MP are marked inactive.

**1.4 Version history and effective-dated assignments.** New tables `mp_versions` and `cp_versions` (full row snapshot, changed_by, changed_at, reason). They are written in the same transaction as every MP or CP change, and seeded with one row per current item. New tables `cp_assignments` and `mp_assignments` (emp_id, responsibility = owner | reviewer | approver, is_primary, valid_from, valid_to) are seeded as follows. `cp_owners` ∪ `emp_cps` becomes CP responsibility `owner`, and `mp_owners` ∪ `emp_mps` becomes MP responsibility `owner`, with `is_primary = 0` until OD8 names the primary owner. No reviewer or approver rows are seeded. The legacy owner tables stay in sync during Phase 1 so the existing UI keeps working. Sync runs one way only: the assignment tables win, and the legacy tables are rewritten from them. `/api/health` reports any mismatch. Weight and structured target fields join the version tables in Phase 2.

**1.5 Person registry and transfers.** `master.persons` (global person id, emp_code, current department) is seeded from existing employees. `POST /api/employees/<id>/transfer` (master_admin) attaches `master.db` and the target department DB to the source connection and, in one SQLite transaction spanning all three files, creates the employee there with the same person id and updates `persons`. This is atomic because all three use the rollback journal, as asserted by the runner. It closes the source employee's assignments (`valid_to`) and marks them transferred. History stays in the source department and remains reportable. The transfer audit row is written through the same connection inside the same transaction (`log_audit(conn=…)`), so it commits or rolls back with the transfer. `log_audit` gains an optional `conn` parameter for any caller already holding a master.db write lock.

**1.6 Permission service (D2, D3, D17, N6, N7).** `services/permission_service.py` defines capabilities (for example `mpcp.edit`, `assign.manage`, `perf.submit.own`, `perf.submit.any`, `perf.edit`, `perf.delete`, `fy.lock`, `fy.delete`, `users.manage`, `reports.view`).
- **System roles:** master_admin, dept_admin, dept_head, management_viewer, staff. Existing role values map as follows: `master_admin` → master_admin, `dept_admin` → dept_admin, `moderator` → dept_head (OD6), `user` → staff. `management_viewer` is assigned only by master_admin through user edit. Live data has 2 users, both master_admin.
- **`tab_permissions` stays for UI tab visibility only.** The server never reads it for authorisation. Capabilities per role are defined in code, and the existing tab editor keeps working.
- **User → employee link by id, not code.** Migration 0003 adds `users.employee_id` (and, from 1b, `users.person_id`), backfilled from the current `users.emp_code` match among active employees; ambiguous matches go to OD11. Read scope, ownership checks and imports use the id, never the reusable `emp_code`. Imports that update on `emp_code` match only active (non-deleted) rows.
- **Business responsibilities** (CP owner, MP owner, reviewer, approver) come from the assignment tables, not from the role.
- **Every route carries exactly one of three markers:**
  - `@requires(capability)`
  - `@login_only` (any authenticated user, including one flagged `must_change_password`): `/`, `/change_password`, `/api/auth/me`, `/api/samples/<fname>`
  - `@public`: `/login`, `/logout`, `/static/*`

  A test enumerates `app.url_map` and fails if any route has no marker, so no future route can ship unprotected. A second test asserts that every `@login_only` route is either read-only (GET) or limited to the user's own data. The only `@login_only` mutation allowed is `POST /change_password` for the user's own password. A third test asserts the app never emits `Access-Control-Allow-*` headers. Multipart import uploads also go through `apiFetch()`.
- **Escalation fixes:** only master_admin creates master_admins; dept_admin manages only users in its own department and cannot assign master_admin; password reset and edit check department.
- **Login:** 5 failed attempts per username lock it for 15 minutes (OD9). Counters live in `users.failed_logins` / `users.locked_until`. Attempts on unknown usernames go to the `login_attempts` table, keyed by client IP. The per-IP limit is deliberately much higher than the per-username limit: `MPCP_LOGIN_IP_MAX_ATTEMPTS`, default 50 per 15 minutes, because all staff may share one office NAT address. It applies to known and unknown usernames alike, so behaviour does not reveal which usernames exist. A correct password for a different username from the same IP is never blocked by another user's failures. For a known username, repeated lockouts add a progressive delay instead of extending the lock indefinitely. Client IP comes from Werkzeug `ProxyFix` with exactly one trusted hop (the HF proxy), set by `MPCP_TRUSTED_PROXIES` (default 0 for local runs). Locks always expire after 15 minutes, so no one can permanently lock out `admin`. A master_admin can clear any lock from the admin panel, and `tools/unlock_user.py <username>` clears one from the server shell. Each attempt is audited.
- **CSRF:** the synchronizer token from 0.5 protects every mutating request, both `/admin` form posts (hidden field) and JSON API calls (`X-CSRF-Token`). A missing or wrong token gets 403 `csrf_failed`. `X-Requested-With` stays as defence in depth. In `index.html`, one `apiFetch()` wrapper adds both headers, and all 30 `fetch(` calls (only 2 send it today) are routed through it. A test greps `index.html` for any bare `fetch(` outside the wrapper.
- **Other fixes:** dashboard layouts are keyed by the session user. Photo changes need dept_admin or the employee themself.
- **Read scope** for staff follows OD6.

**1.7 Verified Nepali calendar (D8, N2).** `services/calendar_service.py` converts AD↔BS from a month-length data table, not from AD month names. The data source follows OD5. Recommended: the `nepali-datetime` package as the source, after confirming on PyPI that it is maintained and covers BS 2075–2100. Every month boundary for FY 2081-82 to 2083-84 is cross-checked against an official calendar by the owner. FY = BS year starting 1 Shrawan; quarters follow the manual's mapping. `/api/fy_from_date`, `/api/bs_today`, Quick Entry and imports switch to it. Dates outside the data range are rejected, never defaulted. Tests: first and last day of every BS month in three FYs (72 dates); 14–17 July of 2024–2027; and dates one day outside the table's range at both ends, which are rejected (including in imports with historical dates). If the package is chosen, it is pinned in `requirements.txt` in this step.

**1.8 FY lock on every write path (D4).** One `calendar_service.assert_writable(db, fy, user)` is called from the single write helper (1.9) and directly by every path that changes performance data. That covers `perf_api` POST, `perf_record` PUT and DELETE, `perf_quick`, `import_perf`, `import_perf_simple`, `perf_bulk_delete`, `perf_bulk_delete_fy`, `clear_cache` and `delete_cache`.
- Lock state stays in `perf_cache.locked`, with new columns `locked_by`, `locked_at` and `lock_reason`.
- Lock and unlock need `fy.lock` (OD6), require a reason and are audited.
- Deleting a whole FY needs `fy.delete`, an unlocked year and a typed confirmation. The endpoint takes its own backup in the same request before deleting, and aborts if that backup fails.

**1.9 Race-free submission write (D5, part of D9, part of D1).** `services/submission_service.write_result()` runs its checks in a fixed order: capability (`perf.submit.any` short-circuits the ownership checks, so admins without an employee link can enter results), then the user→employee link (`not_linked`), then the CP (exists, active, not deleted), then ownership (`not_owner`), then the FY lock. It then writes inside `BEGIN IMMEDIATE` with `INSERT … ON CONFLICT(emp_id, cp_id, period_key) DO UPDATE`. Mode `add` keeps today's intended "accumulate daily entries into the month" behaviour, now atomic. Mode `replace` is a correction. It applies when `overwrite` is sent, needs `perf.edit` and is audited with old and new values. `overwrite` without `perf.edit` is rejected with HTTP 403 and nothing is written; it never falls back to add mode. Explicit status overrides (C, NC, NA) are accepted only in replace mode and stored as given, with NA stored as NA. The C/NC formula itself is unchanged until Phase 2. `write_result()` rejects a NULL `emp_id`, `cp_id` or `period_key`, because NULL keys never conflict on the unique index and would create parallel rows.

**Add-mode merge rules.**
- `total`, `compliant` and `non_compliant` accumulate.
- `pct_compliant`, `pct_nc` and the computed status are recomputed from the accumulated counts.
- `actual_val` keeps today's behaviour (the larger value).
- `target_val` is taken from the CP at write time.
- Notes are appended with a date prefix.
- An explicit C/NC/NA override in an add-mode entry is rejected with 400 `override_requires_replace`; overrides are set only through replace mode.

Every mutating submission carries an `Idempotency-Key` (a UUID per form submission, generated by `apiFetch()`). `write_result()` stores keys in the department DB table `idempotency_keys(user_id, key, body_sha256, response_json, created_at)` with `UNIQUE(user_id, key)`. The key row is inserted in the same `BEGIN IMMEDIATE` transaction as the perf write, which closes the race between two identical in-flight requests.
- A replay with the same body returns the stored response.
- A replay with a different body returns 422 `idempotency_key_reused`.
- Keys older than 24 hours are purged at startup.

So a retry, a lost response or a resubmit never adds twice. Only `busy`, raised before the write starts, is retried automatically.

**Every perf write path goes through `write_result()`**, so no write bypasses the unique key:
- `perf_quick` (app.py:1420): add mode, or replace with `overwrite`.
- `perf_api` POST (app.py:1321): replace when the posted id exists (needs `perf.edit`, else 403), otherwise add.
- `perf_record` PUT: replace; needs `perf.edit`. If fy, month, employee or CP changes, `assert_writable` runs on both the old and the new FY, and both checks, the move and both audit entries happen inside one `BEGIN IMMEDIATE` transaction. If the new key already holds a row, the PUT is rejected with 409.
- `import_perf` (app.py:2518, `INSERT OR IGNORE`): keeps today's skip-existing behaviour. A row whose key already exists is skipped and reported as "skipped: exists", never overwritten.
- `import_perf_simple` (app.py:3089): replace per row, as today, for importers holding `perf.edit`. For others, a row whose key exists is rejected and reported per row, and new keys are added.

No `INSERT OR REPLACE` or `INSERT OR IGNORE` on `perf` remains. A test greps app.py for both.

**1.10 Audit service (D22).** `log_audit` gains `dept_code`, `entity`, `old_value`, `new_value` and `reason`. It is called for MP/CP create, edit and delete, assignment changes, every performance write and correction, FY lock and unlock, user and permission changes, imports (per row outcome summary) and transfers. For destructive and replace writes (perf row and bulk delete, replace mode, whole-FY delete, hard delete, Restore, transfer), the audit row is written through `log_audit(conn=…)` on the same connection with `master.db` attached, inside the same transaction. If the audit write fails, the whole change rolls back and the request returns 500 `audit_failed`. SQL in attached transactions always qualifies names (`master.audit_log`, `main.perf`). These transactions stay short and take the master.db lock only for destructive paths. A long import in department A must make a concurrent delete in department B return 503 `busy` within the busy timeout, never hang. For non-destructive writes, an audit failure is logged to stderr with the request id. There is no route that edits or deletes audit rows, and none is added.

**1.11 Creator crashes (D14).** Replace `.get` calls on `sqlite3.Row` in `mpcp_publish` and `hod_cascade_publish` with dict conversion. Regression tests MD-02 and MD-03.

**1.12 Provisional-scores banner.** Dashboards and reports show "Scores are provisional until the scoring rules are approved" until Phase 2 ships. The text is a single constant in `index.html`. Removing it is a named task in the Phase 2 gate. The owner sets a target removal date at the checkpoint 1b gate, so the banner cannot quietly become permanent.

**1.13 Hardening found in the CEO review** (checkpoint 1a, except two items: the restore-stage rule ships with 0.9 in Phase 0, and the transfer rule ships in 1b):
- Every connection sets `PRAGMA busy_timeout = 5000`. A write still blocked after 5 s returns HTTP 503 "busy, retry".
- The global 500 handler returns a generic message plus a request id. The exception and request id go to stderr. It no longer returns `str(e)`.
- `restore-stage` accepts only files up to 50 MB that start with the SQLite header and match the checksum manifest.
- Quick Entry and import buttons disable while a request is in flight, so a double click cannot add twice.
- Transfer to a deactivated department is rejected with 409 (1b).
- Index `audit_log(ts)`.
- Every rejection names its reason in the UI (locked FY, closed CP, not the owner, duplicate key), never a generic failure.

**1.14 UI contract for the integrity changes** (checkpoint 1a; reuses the existing `toast()`, modal system, `esc()` and `:root` CSS variables in `index.html`):
- **Error format.** Errors are RFC 9457 `application/problem+json`: `type` (a link to the code's anchor in `docs/errors.md`), `title`, `status`, `detail`, `instance` (the request id), plus `code` and `details` as extension members. Messages name the actual values:
  - duplicates name the conflicting value and the existing row ("CP ref MGR-CP-1.1.2 already exists; edit it, or Restore it if deleted");
  - date errors echo both the date-derived and the submitted FY/month, and give the supported BS range;
  - capability errors name the capability and the role, and who can grant it ("Requires perf.edit (dept_admin); ask your department admin");
  - `dept_required` names `POST /api/auth/switch_dept`.

  Typed confirmations are enforced by the server (`confirm=<FY or dept code>` in the body), not only by the UI. The Backups panel offers no download: backup files contain password hashes and stay on the server.
- **Error catalogue.** Codes and copy:
  - `fy_locked`: "FY <fy> is locked by <user>: <reason>"
  - `cp_closed`, `cp_deleted`: "This CP is closed / deleted"
  - `not_owner`: "You are not an owner of this CP"
  - `duplicate_key`, `duplicate_ref`, `duplicate_emp_code`
  - `date_fy_mismatch`, `date_out_of_range`
  - `password_change_required`, `dept_required`, `locked_account`
  - `csrf_failed`, `not_linked`, `override_requires_replace`, `idempotency_key_reused`, `audit_failed`
  - `busy`: "The system is busy. Your entry was not saved. Retry"
  - `forbidden_capability`: "Requires <role>"
  - `server_error`: "Something went wrong (ref: <request id>)"

  Placement: errors show inline on forms, in the per-row table for imports, and as a toast only for background actions. A test fails if any server code lacks a UI string.
- **`apiFetch()` behaviour:**
  - 401 saves the unsent Quick Entry form to sessionStorage, goes to login, then restores the form.
  - 403 `password_change_required` redirects to the change-password page.
  - 400 `dept_required` opens the department picker.
  - 503 retries once after 1 s, then shows `busy` and keeps the form.
  - 500 shows `server_error` with a copyable request id.
  - Every mutating call disables its trigger while in flight.
- **Lock state shown up front.** FY selectors show a lock icon with "Locked by X on date: reason". Quick Entry, import and edit views for a locked FY become read-only before the user types.
- **Add vs replace in Quick Entry.** Before submit, the form shows "Current total: N. This entry adds M, giving N+M". Users with `perf.edit` get a separate "Correct total (replace)" action. Its dialog shows old → new and requires a reason. Users without `perf.edit` never see it.
- **Import results view.** After an import, a summary bar ("A added, R replaced, S skipped, X rejected") sits above a per-row table (row number, key, outcome, reason). Rejected rows can be downloaded as CSV.
- **One destructive-confirm dialog**, used for whole-FY delete, department deactivation and removal, and hard delete:
  - It states the scope ("Deletes 1,240 rows for FY 2082-83 in Sales"), says a backup is taken first, and requires typing the exact FY or department code.
  - Progress shows "Taking backup before delete…".
  - On failure: "Backup failed; nothing was deleted."
- **Soft-deleted and closed items.** Reports show them muted, with a "Deleted <date>" or "Closed" tag. Master lists get a "Show deleted" toggle (dept_admin and above), with a **Restore** action that is audited.
- **Capability-aware actions.** `/api/auth/me` returns the user's capabilities. Delete, Replace, Lock, Transfer and Restore are hidden or disabled with a "Requires <role>" tooltip when the user lacks them. The tab editor states that it controls visibility only.
- **Staff scope in analytics.** For staff, dashboards and charts aggregate only the staff member's own rows (consistent with OD6), never department totals.
- **Empty states:**
  - "No results recorded for you in FY <fy> yet"
  - "Your account is not linked to an employee record; contact your department admin"
  - "No active CPs assigned to you"
- **Banner placement (1.12).** Directly above the score figures on Dashboard and every Reports tab (overview, YoY, employee, MPCP, location), in neutral warning styling, not dismissible. Also printed in the header of every CSV and Excel export.
- **Persistence warning.** master_admin sees a warning banner when `/api/health` reports `persistent: false`, meaning the data directory may not be persistent.
- **FY lock dialog.** Visible only with `fy.lock`. A required reason field; lock history is shown in a details panel.
- **Backups panel** (master_admin):
  - lists the kept backups with dates;
  - "Back up now" button;
  - "Stage restore" with file upload, whose rejections use the catalogue;
  - a persistent "Restore pending; applies on next restart" banner once a restore is staged.
- **Owner data-issue review.** `tools/migrate.py` writes the `migration_report` and duplicate pre-check results as CSV files in `DATA_DIR/reports/`. The owner reviews those files; there is no in-app view in Phase 1.

**1.15 Transfer dialog** (checkpoint 1b). On the employee row (master_admin only):
1. Pick a target department; only active departments are listed.
2. Preview: "Closes N CP assignments; past results stay in <source>".
3. Choose an effective date, then confirm.

Afterwards the source row shows "Transferred to <dept> on <date>".

**Checkpoints.** Phase 1 lands in two merges, each with its own test gate:
- **1a:** 1.2, 1.3, 1.6, 1.7, 1.8, 1.9, 1.11, 1.12, 1.13 (except the restore-stage and transfer items), 1.14, plus the 1.10 schema change and `log_audit` extension (old/new value, reason, dept_code) that 1.6, 1.8 and 1.9 audit through. In 1a, ownership checks (1.6, 1.9) read the existing `cp_owners` ∪ `emp_cps` tables.
- **1b:** 1.4, 1.5 and 1.15, which switch ownership checks to `cp_assignments`, plus the remaining 1.10 audit call sites (MP/CP versions, assignments, transfers).

1a closes every P0 in this plan. 1b closes the history and traceability requirements.

**Department isolation tests** (both gates) use two synthetic departments, A and B. A user of A gets only A's rows from every list endpoint. A user of A gets 403 or 404 when addressing any id from B. The `?dept=` parameter is ignored for non-master users. A master_admin sees B only after switching department.

**Checkpoint 1a gate:** all of these pass, and results are recorded in `MPCP_TEST_RESULTS.md`:
- AUTHZ-01…07, LOCK-01/02, MD-01…06, IMP-03, DB-01/02 and CAL-*.
- CONC-01: 12 concurrent add-mode submissions of 10 for the same employee, CP and month leave **exactly one row with total = 120**.
- Route-coverage test, `apiFetch` grep test, perf-REPLACE grep test and department isolation tests.
- Staff read-scope test: a staff user linked to employee E reads only E's perf rows from `/api/perf`, analytics and exports (OD6 default).
- Perf-delete test: a staff user gets 403 on all three perf delete paths, and an allowed delete writes the old row values to the audit log.
- Department-delete test: deleting a department with perf rows deactivates it, and its DB file still exists.
- 1.13 tests: a write blocked past busy_timeout returns 503; a forced 500 response body contains no exception text and carries a request id.
- 1.14 tests: every server error code has a UI string and a `docs/errors.md` entry; Restore of a soft-deleted CP works and is audited.
- DX tests:
  - replaying the same `Idempotency-Key` adds once;
  - a forced audit failure on a perf delete rolls back the delete and returns `audit_failed`;
  - the migrate lock times out with `migrate_lock_held`;
  - a failed staged restore leaves the old data live and creates `restore-failed-<ts>/`;
  - a server-side confirm mismatch is rejected.
- **Browser checks** (via `/qa` on a local run), covering:
  - first login after key rotation through the forced password change;
  - add, then replace, in Quick Entry, with the totals shown correctly;
  - an import with mixed outcomes, showing the results table;
  - a locked-FY entry attempt, where inputs are read-only;
  - delete a CP, then view a report showing it tagged "Deleted";
  - a staff dashboard showing only own data.
- Eng tests:
  - a user is created after migration 0002;
  - no positional INSERT remains;
  - a failure injected mid-migration leaves the DB unchanged;
  - a staged restore after an app kill with a stale journal ends all-or-nothing;
  - one user's wrong passwords from the office IP never block another user's correct login;
  - a reused emp_code after a soft delete does not widen any staff read scope;
  - two parallel identical Idempotency-Key requests write once;
  - an admin with no employee link completes Quick Entry;
  - a cross-department lock-contention case returns 503;
  - the employees rebuild preserves row counts and the id checksum.
- Migrations 0003+ dry-run on a backup taken from production (not only a local copy), then applied to a second copy, with before and after row counts equal per table and an empty schema diff.

**Checkpoint 1b gate:** all of these pass, and results are recorded in `MPCP_TEST_RESULTS.md`:
- HIST-01 (a CP target change writes a `cp_versions` row and an audit row with old and new values).
- Assignment effective dates: a closed assignment no longer authorises submission for later periods.
- Transfer test: an employee moves A→B with the same person id. A's history is still reported. A failure mid-transfer leaves all three DBs unchanged. A transfer to a deactivated department returns 409.
- Department isolation tests re-run.

### Out of scope here (Phase 2 and later)

C/NC and RAG formula, weightage, structured targets, the single scoring service and report consistency (D1 rule, D9 full, D10, D11, D12, D19, D20, N3, N4). Also review and approval workflow, evidence, expected-submission calendar, CAPA, blueprint split, WSGI server (N8).

### Owner decisions needed before or during implementation

| ID | Decision | Recommended default |
|---|---|---|
| OD1 | Approve committing the uncommitted working tree to branch `fix/phase-0-1` | Yes |
| OD2 | Purge secrets and personal files from git history (GitHub and HF Space) and force-push, or rotate only | Purge regardless. Employee personal data (photo, named workbooks) and the signing key were committed, and repo visibility is unverified, so assume exposure. Rotating the key does not remove personal data from history. |
| OD3 | Is the HF Space the production deployment, with persistent storage on? Who sets its secrets? Will users open it through the huggingface.co page (iframe) or the direct `*.hf.space` URL? **Must be resolved before Phase 0 starts.** | Owner confirms; if HF, use `SameSite=None; Secure` plus synchronizer CSRF tokens |
| OD4 | Keep per-department DB files in Phase 1 (re-evaluate at Phase 2) or unify now | Keep per-department files |
| OD5 | Calendar data source and who verifies boundary dates | `nepali-datetime` plus owner verification |
| OD6 | Can staff see colleagues' results? Who may lock or unlock an FY? Who may delete an FY? What does the existing `moderator` role become? | Staff see own results only; master_admin locks and deletes; moderator → dept_head |
| OD7 | Keep "add to month" accumulation for daily entries, plus an explicit "replace" correction | Yes |
| OD8 | Primary owner for each of the 5 live CPs; fix the live target and frequency typos | Owner supplies |
| OD9 | Session lifetime and login lockout | 12 h; 5 tries, then 15 min lock |
| OD10 | Are `admin.db` and `scm.db` obsolete? Does `Compiled_MPCP_Upload.xlsx` contain real employee data? | Preserve in backup; keep untracked |
| OD11 | How to resolve any duplicate refs, emp_codes or perf keys the dry run finds | Owner decides per row; none found in the audited copies |



<!-- autoplan-accepted:ceo -->
- Step 0.1 branches from local `main`, commits the working tree snapshot, then merges `origin/main` resolving `index.html` to the local version only after a per-hunk check proves every remote hunk present locally; on any missing hunk it stops and shows it to the owner; `stash@{0}` untouched; nothing pushed. Verify: `git diff 70d212a origin/main -- index.html > remote.patch` then `git apply --reverse --check remote.patch` succeeds against the branch's index.html; `git log --oneline fix/phase-0-1` shows the snapshot and merge commits.
- Step 0.11 `GET /api/health`, master_admin only, reports DATA_DIR and persistence, per-DB migration version, last backup age and key source, never the key value. Verify: role test (non-master gets 403); response contains no secret material; used in the Phase 0 gate after a restart.
- Step 1.1 (dry-run flag of the runner built in 0.5b) `tools/migrate.py --dry-run <copy-dir>` runs pending migrations on copies only and reports per-DB changes and duplicate pre-checks. Verify: originals' checksums unchanged after a dry run; report lists salesmarketing.db column additions.
- Step 1.12 provisional-scores banner on dashboards and reports until Phase 2, single constant in index.html. Verify: manual check on dashboard and each report tab.
- Phase 1 lands as checkpoints 1a (1.2, 1.3, 1.6, 1.7, 1.8, 1.9, 1.11, 1.12, 1.10 schema and log_audit extension) and 1b (1.4, 1.5, remaining 1.10 call sites), each with its own written test gate and merge; scope unchanged. The migration runner core moves to Phase 0 step 0.5b.
- Spec-review fixes (iteration 1, all accepted): 0.2 backs up HEAD-only and stash DBs; 0.3 explicit file lists; Phase 0 re-estimated to 4–6 days; runner backs up only when migrations are pending, takes a file lock and asserts non-WAL journals; period_key rolls all frequencies up to the BS month in Phase 1; backfill keeps stored months and reports mismatches and unresolvable rows in `migration_report`; every delete path (6 named) is soft; all 8 `INSERT OR REPLACE` sites on mps/cps/employees become explicit insert/update with 409 on duplicates; role mapping table and tab_permissions as UI-only; lockout counters in users and login_attempts; one apiFetch wrapper for all 30 fetch calls; FY lock columns on perf_cache; FY delete takes its own backup; overwrite without perf.edit returns 403; restore checks `.app.pid`; transfer transaction spans three attached DBs; nepali-datetime pinned in 1.7; banner removal is a Phase 2 gate task; CONC-01 asserts one row with total 120; isolation tests defined. Verify: each item is present in the Implementation plan text.
- Spec-review fixes (iteration 2, all accepted): history purge runs on a fresh mirror clone, stash exported first, branch rebased onto purged main; migration 0001 is idempotent (CREATE IF NOT EXISTS plus missing-column ALTERs); versions pinned (Werkzeug 3.1.6, huggingface_hub 1.18.0); HF restore via staged `restore-pending/` folder applied at next start; ported tests carry their fixing phase and are xfail(strict) until then, with SEC-01 and DB-01 required at the Phase 0 gate; Phase 0 gate includes the /api/health check after an HF restart when OD3 confirms HF; period key uses the BS month of the entry date; department delete deactivates instead of removing files; perf deletes need `perf.delete` and audit old values; explicit route markers (superseded in iteration 3 by the three-marker rule below); lockout uses ProxyFix with configured trusted hops, locks always expire, master_admin can clear locks in the UI or via `tools/unlock_user.py`; every perf write path (lines 1321, 1420, 2518, 3089 and PUT) goes through `write_result()`, with a grep test forbidding REPLACE/IGNORE on perf; 1a gate adds staff read-scope, perf-delete and department-delete tests. Verify: each item is present in the Implementation plan text and each named test exists in tests/.
- Spec-review fixes (iteration 3, all accepted; loop at its 3-launch cap, fixes verified against the plan text, not re-reviewed): HF data cutover with row-count gate before the first sync without data/; MPCP_DATA_DIR required in containers plus a persistence sentinel reported by /api/health; scm.db fallback removed (master_admin without department gets 400; no DB opened unauthenticated); OD2 covers the HF Space repo history; migrations declare target master or department with per-DB tracking; employees rebuilt with a partial unique emp_code index; '' emp_id/cp_id become NULL; dry-run duplicate check is a 1a precondition with OD11 for resolution; dateless writes use validated fy/bs_month and disagreement returns 400; three whole-FY delete endpoints share the fy.delete rule; CP delete no longer cascades to perf; three route markers (@requires, @login_only for / /change_password /api/auth/me /api/samples, @public for /login /logout /static); perf_api POST replace and perf_record PUT need perf.edit, PUT checks both FYs and returns 409 on key collision; import_perf keeps skip-existing semantics; import_perf_simple replaces only for perf.edit holders; transfer audit written via log_audit(conn=…) inside the transfer transaction. Verify: each item is present in the Implementation plan text.
- CEO-voice and review-section items (all accepted): OD2 default is purge regardless (GitHub and HF history); OD3 must be resolved before Phase 0 starts; both live master_admin accounts flagged must_change_password; scoring policy drafted in parallel and signed off before 1b, with period_key revisited before 1b merges if period semantics change; "Why SQLite stays" stated, Postgres costed with OD4 at the Phase 2 gate; adoption measure tracked (one department records a real month in-app after 1a), not a gate; banner removal date set at the 1b gate; step 1.13: busy_timeout 5 s then 503, generic 500 with request id, restore-stage ≤ 50 MB with SQLite header and checksum check, submit buttons disabled in flight, transfer to a deactivated department returns 409, audit_log(ts) index, named rejection reasons in the UI. Verify: each item is present in the Implementation plan text; tests exist for busy 503, the 500 body containing no exception text, restore-stage rejection, and transfer to an inactive department.
- Close-verification fixes: 1.13 belongs to checkpoint 1a, except the restore-stage rule (Phase 0, tested at the Phase 0 gate) and the transfer rule (1b, tested at the 1b gate); 1a gate lists the busy-503 and generic-500 tests; `perf.delete` is in the 1.6 capability list. Verify: these appear in the checkpoint list and the three gates.
<!-- /autoplan-accepted:ceo -->

<!-- autoplan-accepted:design -->
- Step 0.12 ships with Phase 0. It covers the forced password change page (copy, inline rules, inline errors, redirect to `/`), JSON 403 `password_change_required` handled by `apiFetch()`, generic login failure and lockout copy that does not reveal usernames, the admin "Locked until" column with a confirmed "Clear lock", the one-time release note, and the master_admin department picker landing state with a header badge and full reload on switch. Verify: the Phase 0 gate browser check of the deploy-day path and of the lockout copy.
- Step 1.14, checkpoint 1a, covers:
  - the error catalogue with copy and placement rules;
  - `apiFetch()` handling for 401 (with Quick Entry draft restore), 403, 400, 503 retry and 500 with request id, plus in-flight disable for all mutating calls;
  - read-only lock state shown up front;
  - the add-vs-replace preview, with a separate audited replace dialog only for `perf.edit` holders;
  - the import summary and per-row table with a rejected-rows CSV;
  - one destructive-confirm dialog with scope, typed code, backup progress and failure copy;
  - muted deleted/closed items with a "Show deleted" toggle and an audited Restore;
  - capability-aware actions from `/api/auth/me`, staff analytics limited to own rows, and the empty-state copy;
  - banner placement above scores on Dashboard and every Reports tab and in export headers;
  - the master_admin persistence warning, the FY lock dialog with required reason, and the Backups panel with restore-pending banner;
  - owner data-issue review via CSV files in `DATA_DIR/reports/`.

  Verify: the error-code UI-string test, the Restore test, and the 1a gate browser checks (first login, add then replace, mixed import, locked FY, deleted CP in a report, staff dashboard).
- Step 1.15 transfer dialog in checkpoint 1b: active target departments only, a preview of closed assignments, an effective date, and a "Transferred to" marker afterwards. Verify: transfer test plus a manual browser check.
<!-- /autoplan-accepted:design -->

<!-- autoplan-accepted:dx -->
- Step 0.13 (Phase 0) covers:
  - a README quickstart, tested on a fresh clone on Windows and Linux in under 5 minutes;
  - `tools/create_admin.py` (non-interactive, `--password-stdin`, flags `must_change_password`), with startup exiting `no_admin` and naming that command unless `MPCP_ALLOW_NO_ADMIN=1`;
  - `tools/seed_demo.py`, which reuses the test fixtures and refuses a non-empty `DATA_DIR`;
  - a shared CLI contract for every tool: `--data-dir`, `--help`, `--json`, exit codes 0/1/2, stderr, and `--yes` with no prompt when stdin is not a TTY;
  - the env-var table and `.env.example`, with `MPCP_SECRET_KEY` (falling back to `SECRET_KEY`) and env overrides for login attempts, lock minutes, busy timeout, backup retention, restore size and auto-migrate;
  - coded startup failures with context, fix command and log path: `config_missing_data_dir`, `migration_failed`, `duplicates_found`, `backup_failed`;
  - `docs/errors.md`, the runbook, the CSV schema doc, the capability matrix doc, and `MPCP_TEST_RESULTS.md` generated from junitxml.

  Verify: the Phase 0 gate quickstart and tool exit-code checks.
- Step 0.9:
  - App liveness and the migration lock use SQLite exclusive locks on `.app.lock.db` and `.migrate.lock.db`. These are cross-platform and auto-release, and they supersede the `.app.pid` check recorded in the CEO block.
  - `restore.py --list` and `restore.py <backup-id> [--dry-run] [--yes]`.
  - An HF staged restore is atomic per DB. On failure, the old data stays live, the folder becomes `restore-failed-<ts>/`, and the failure is reported, never silently retried.

  Verify: the restore-failure test.
- Step 1.1: the migrate lock waits at most 30 s and then reports `migrate_lock_held`. `MPCP_AUTO_MIGRATE=0` refuses startup while migrations are pending and names `migrate.py --apply`. Rollback means restoring the pre-migration backup. Verify: the lock-timeout test.
- Step 1.9: an `Idempotency-Key` on every mutating submission, keys kept 24 hours, the original result returned on replay, and only `busy` raised before the write is auto-retried. Verify: the replay test.
- Step 1.10: destructive and replace writes write their audit row in the same transaction via `log_audit(conn=…)` with `master.db` attached. An audit failure rolls back and returns 500 `audit_failed`. Verify: the forced-audit-failure test.
- Step 1.6: the per-IP login limit also applies to known usernames. Verify: the login enumeration test.
- Step 1.14:
  - RFC 9457 problem+json, with a `type` anchor into `docs/errors.md` and `instance` set to the request id;
  - messages that name the values (duplicates, date mismatch, capability and granting role, `dept_required` endpoint);
  - typed confirmations enforced by the server;
  - no backup download.

  Verify: the code-catalogue doc test and the server confirm-mismatch test.
<!-- /autoplan-accepted:dx -->

<!-- autoplan-accepted:eng -->
- Step 0.5c (Phase 0) covers:
  - conversion of every positional `INSERT … VALUES` (about 30 sites) and every index-based row read on altered tables to named columns, with a grep test;
  - runner connections with `isolation_level=None`, explicit `BEGIN IMMEDIATE`/`COMMIT` per migration, no `executescript` inside migrations, and PRAGMA/ATTACH before BEGIN, with a mid-migration failure test asserting an unchanged checksum and `schema_migrations`;
  - a per-DB schema identity check by name, with the dry run printing the diff and the gate requiring it empty;
  - a single `get_master_conn`;
  - the stated threading model: per-request connections, the lock connection never used by handlers, and concurrency tests on real threads.

  Verify: those tests pass at the Phase 0 gate.
- Step 0.5: `MPCP_COOKIE_SAMESITE` (Lax locally, None plus Secure on HF), with a synchronizer CSRF token on every mutating request sent as `X-CSRF-Token` by `apiFetch()`, rejection with `csrf_failed`, and `X-Requested-With` kept. Verify: the HF gate browser check of login through the huggingface.co page and the direct URL, plus a CSRF rejection test.
- Step 0.9 restore:
  - integrity check of temp files;
  - removal or absence check of `-journal`, `-wal` and `-shm`;
  - all-or-nothing renames, reversed from pre-restore copies on any failure;
  - pinned pre-migration and pre-restore backups outside the keep-30.

  Verify: the 2nd-of-3 rename failure test and the stale-journal test.
- Step 0.2: extraction via `git cat-file blob` from Git Bash with SHA-256 matching the blob. Verify: checksums recorded at the Phase 0 gate.
- Steps 0.1 and 0.4: a `git diff --stat` check of all remote-changed files; the purge runs before 0.3, after which the repo is re-cloned and 0.1/0.3 are re-applied on the purged base. Verify: the git log shows that order.
- Step 0.5 and `/api/health`: `persistent: true|false|unknown` by the process-start rule, plus the `remote_addr`/XFF echo to measure proxy depth. Verify: the health test and the HF gate.
- Step 1.1: `migrate.py --apply` refuses while the app lock is held. Verify: a test.
- Step 1.2:
  - the employees rebuild by SQLite's 12-step procedure, with index and trigger recreation and row-count plus id-checksum assertions;
  - the production dry run uses a backup taken from production, via the owner-only audited download or `POST /api/admin/migrate-dry-run`;
  - `users.employee_id` (later `person_id`) is backfilled, with read scope and ownership by id and active-row matching in imports.

  Verify: the rebuild test, the gate dry-run citation and the reused-emp_code test.
- Step 1.6:
  - the per-IP limit is `MPCP_LOGIN_IP_MAX_ATTEMPTS` (50 per 15 minutes) and never blocks another user's correct password;
  - a progressive delay applies on repeated lockouts;
  - marker tests require `@login_only` routes to be read-only or self-scoped (only `POST /change_password` mutates);
  - a test asserts no CORS headers are emitted, and multipart uploads go through `apiFetch`.

  Verify: those tests.
- Step 1.9:
  - check order: capability → link → CP → ownership → FY lock;
  - NULL keys are rejected;
  - add-mode merge rules: counts accumulate, percentages and status are recomputed, `actual_val` takes the max, `target_val` comes from the CP, notes are appended, and an override in add mode returns 400 `override_requires_replace`;
  - the `idempotency_keys` table has `UNIQUE(user_id, key)` and is written in the same transaction; a different body returns 422 `idempotency_key_reused`, and keys are purged after 24 hours;
  - a key-changing PUT locks both FYs and writes both audit entries in one transaction.

  Verify: the parallel-key, admin-without-link and merge-rule tests.
- Step 1.10: qualified names in attached transactions, short destructive-only master.db locking, and a cross-department contention test expecting 503 `busy`. Verify: that test.
- Step 1.4: one-way legacy sync (assignments win), with mismatches reported by `/api/health`. Step 1.7: out-of-range dates at both ends are rejected. Verify: those tests.
- New env vars (`MPCP_COOKIE_SAMESITE`, `MPCP_LOGIN_IP_MAX_ATTEMPTS`) and error codes (`csrf_failed`, `not_linked`, `override_requires_replace`, `idempotency_key_reused`, `audit_failed`) are documented. Estimates are raised to Phase 0 at 6–8 days and Phase 1 at 4–5 weeks. Verify: present in the 0.13 table and the 1.14 catalogue.
<!-- /autoplan-accepted:eng -->
## Review record

<!-- autoplan-baseline-edits:ceo {"sourceSha256":"33b2dab8a98a9638a837580aa45fb3488f2ffda0486f2fb5374e5ae3f19756e6","replacements":[{"oldText":"Defects closed here: N1, D7, N5, N9, N10, D18 (Phase 0); D2, D3, D4, D5, D6, D8, D13, D14, D15, D16, D17, D21, D22, N2, N6, N7 (Phase 1); D1 and D9 are partially contained.\n","newText":"**Running in parallel with Phase 1 (owner time, no engineering):** `MPCP_SCORING_POLICY.md` is drafted at the start of Phase 1 for owner sign-off before checkpoint 1b. If the approved policy changes period semantics (for example weekly results), the 1.2 `period_key` format is revisited before 1b merges, so `perf` is not migrated twice.\n"},{"oldText":"### Phase 0 — Secure (2–3 days)\n","newText":"**Why SQLite stays.** The data volume is 1 live department, 38 employees and 0 perf rows, and there are 2 users. SQLite with one worker is adequate at this size. Moving to Postgres is costed at the Phase 2 gate together with OD4, while data is still small.\n\n**Adoption measure (tracked, not a gate):** after checkpoint 1a, at least one department records a real month in the app instead of Excel.\n\nDefects closed here: N1, D7, N5, N9, N10, D13, D18 (Phase 0); D2, D3, D4, D5, D6, D8, D14, D15, D16, D17, D21, D22, N2, N6, N7 (Phase 1); D1 and D9 are partially contained.\n\n### Phase 0 — Secure (4–6 days; includes the migration runner core and porting 48 regression tests)\n"},{"oldText":"3. Merge `origin/main`. Resolve `index.html` in favour of the local version, only after a diff confirms every remote hunk is already present locally.\n","newText":"3. Merge `origin/main`. Resolve `index.html` in favour of the local version, only after a per-hunk check proves every remote hunk is already present locally. The check: `git diff 70d212a origin/main -- index.html > remote.patch`, then `git apply --reverse --check remote.patch` against the local file. It succeeds only if every remote hunk is present. If any hunk is missing, stop and show it to the owner; do not merge.\n"},{"oldText":"**0.2 Off-repo backup.** Copy `data/*.db` and `data/secret.key` to `D:\\ClaudeCode\\MPCP_backups\\<timestamp>\\` with SHA-256 checksums, using the SQLite online backup API for databases. Verify each copy opens and passes `PRAGMA integrity_check`.\n","newText":"**0.2 Off-repo backup.** Copy everything to `D:\\ClaudeCode\\MPCP_backups\\<timestamp>\\` with SHA-256 checksums, before 0.3 or 0.4 runs:\n- `data/*.db` from disk (SQLite online backup API) and `data/secret.key`.\n- `data/admin.db` and `data/scm.db`, which exist only in git `HEAD` (deleted on disk), via `git show HEAD:data/<name>`.\n- The two DB files inside `stash@{0}`, via `git show stash@{0}:data/<name>`.\n"},{"oldText":"**0.3 Stop tracking secrets and personal files (D7, N5, N9).** Add `.gitignore` (`data/`, `*.db`, `*.key`, `backups/`, `*.xlsx` except templates, personal photos, `.gstack/`, `__pycache__/`). Run `git rm --cached` on `data/*`, the personal `.xlsx` and `.jpg` files, `BACKUP/`, `files.zip` and `✕`. Files stay on disk.\n","newText":"Verify each DB copy opens and passes `PRAGMA integrity_check`. Whether `admin.db` and `scm.db` are obsolete is owner decision OD10. They are preserved either way.\n"},{"oldText":"**0.4 History purge (owner decision OD2).** If approved, run `git filter-repo` to remove `data/`, `secret.key` and personal files from all history, then force-push `main`. This is destructive and outward-facing. It is only done after explicit approval and after the owner confirms no other clones need preserving. If not approved, the key rotation in 0.5 still makes the leaked key useless.\n","newText":"**0.3 Stop tracking secrets and personal files (D7, N5, N9).** Add `.gitignore` and run `git rm --cached` (files stay on disk) for:\n- **Untrack:** `data/` (all), `HOD PHOTO.jpg`, `MPCP_EMP000513_Govinda_Upadhyay_20260511.xlsx`, `Team_MPCP_Book_2082-83_20260511.xlsx`, `Compiled_MPCP_Upload.xlsx`, `BACKUP/`, `files.zip`, `✕`.\n- **Ignore, never tracked:** `Master working for claude.xlsx`, `backups/`, `.gstack/`, `__pycache__/`, `*.db`, `*.key`.\n- **Keep tracked** (templates and samples served by `/api/samples`): `Sample_CheckingPoints.xlsx`, `Sample_Employees.xlsx`, `Sample_ManagingPoints.xlsx`, `Sample_Performance.csv`, `sample_portfolio_import.csv`, `MPCP_Perf_Template.csv`, `MPCP_Upload_Template_BLANK.xlsx`.\n\nIf the owner says `Compiled_MPCP_Upload.xlsx` holds no real employee data (OD10), it moves to \"keep tracked\".\n\n**0.4 History purge (owner decision OD2).** If approved, run `git filter-repo` on a **fresh mirror clone**, not this working repo, to remove `data/`, `secret.key` and personal files from all history, then force-push `main` from the mirror. The HuggingFace Space repository has its own git history containing the same files, so it is purged the same way or the Space is recreated (also OD2). The local `stash@{0}` content was already exported in 0.2. Afterwards the working repo is re-cloned. Then `fix/phase-0-1` is rebased onto the purged `main` with `git rebase --onto`, and the old stash is dropped only after its export is verified. This is destructive and outward-facing. It is only done after explicit approval and after the owner confirms no other clones need preserving. If not approved, the key rotation in 0.5 still makes the leaked key useless.\n"},{"oldText":"- `DATA_DIR` = `MPCP_DATA_DIR`, else `/data` when it exists and is writable, else `./data`. Remove `_DATA_DIR`, `_DB_MAP` and the boot seed copy. All paths derive from `DATA_DIR`.\n","newText":"- `DATA_DIR` = `MPCP_DATA_DIR`, else `./data` for local runs. Inside a container (detected by `/.dockerenv` or `SPACE_ID`), `MPCP_DATA_DIR` is required and startup refuses without it. The Dockerfile's `mkdir -p /data` means \"/data exists\" is no proof of persistence. Remove `_DATA_DIR`, `_DB_MAP` and the boot seed copy. All paths derive from `DATA_DIR`.\n- **Persistence check:** at first initialisation the app writes `DATA_DIR/.persist-sentinel` with a random id and timestamp. `/api/health` reports the sentinel's age, so a restart that shows a fresh sentinel proves the directory is not persistent.\n- **Remove the `scm.db` fallback** (`DB`, app.py:56, used by `get_db` at 298–310). Unauthenticated requests never open a DB. A master_admin with no department selected gets HTTP 400 \"select a department\" instead of a silently created `scm.db`.\n"},{"oldText":"**0.6 No factory password (D7).** Migration adds `users.must_change_password`. Fresh install creates `admin` only when `MPCP_ADMIN_INITIAL_PASSWORD` is set, with `must_change_password=1`; otherwise no admin is created and startup prints how to create one. On startup, any existing user whose stored hash matches the documented factory password is flagged `must_change_password=1`. A flagged user can only reach the change-password page until it is changed. Passwords are never printed.\n","newText":"**0.5b Migration runner core (D13).** Phase 0 needs schema changes, so the runner is built here (it was previously 1.1). Its full specification is in 1.1. Phase 0 ships the runner and these migrations:\n- **0001:** the current full schema baseline. It is idempotent: `CREATE TABLE IF NOT EXISTS` for every table, plus `ALTER TABLE ADD COLUMN` only for columns missing in that DB. This is what brings `salesmarketing.db` current. On an already-current DB it changes nothing and is recorded as applied.\n- **0002:** `users.must_change_password`, `users.failed_logins`, `users.locked_until`, plus a `login_attempts` table for unknown usernames.\n"},{"oldText":"**0.7 Docker and dependencies (N10, D7).** Add `.dockerignore` mirroring `.gitignore` plus `.git`, `tests/`, `*.md` except README. Pin `requirements.txt` to the versions installed now (Flask 3.1.3, openpyxl 3.1.5, Werkzeug as installed). Dev-only `requirements-dev.txt` with `pytest`.\n","newText":"Each migration declares `target = master` or `target = department`. `schema_migrations` is tracked separately in each DB file, so master and department migrations share one numbering without conflict. Phase 1 adds later migrations to the same runner.\n\n**0.6 No factory password (D7).** Migration 0002 adds `users.must_change_password`. Fresh install creates `admin` only when `MPCP_ADMIN_INITIAL_PASSWORD` is set, with `must_change_password=1`; otherwise no admin is created and startup prints how to create one. On startup, any existing user whose stored hash matches the documented factory password is flagged `must_change_password=1`. A flagged user can only reach the change-password page until it is changed. Both live master_admin accounts are flagged regardless of whether their hash matches, because the key and hashes were committed. Passwords are never printed.\n\n**0.7 Docker and dependencies (N10, D7).** Add `.dockerignore` mirroring `.gitignore` plus `.git`, `tests/`, `*.md` except README. Pin `requirements.txt` to the versions installed now: Flask 3.1.3, openpyxl 3.1.5 and Werkzeug 3.1.6. The 0.8 workflow pins `huggingface_hub==1.18.0`. Dev-only `requirements-dev.txt` with `pytest`.\n"},{"oldText":"**0.9 Backup and restore (acceptance).** `tools/backup.py` (online backup of `master.db` and every department DB, checksum manifest, keep 30) and `tools/restore.py` (verifies checksums, refuses while the app holds a write lock, saves a pre-restore copy, restores). A master-admin-only `POST /api/admin/backup` triggers the same code. Test: back up, change data, restore, compare row counts and checksums.\n","newText":"**HF data cutover**, before the first sync without `data/`. Today the Space may run on the `data/` copied into the image (app.py:51), so removing it from the image could boot the Space empty. Steps:\n1. Download or record the live Space's current DB contents. Use the existing app's exports if shell access is unavailable.\n2. Deploy the new image with `MPCP_DATA_DIR=/data`.\n3. If `/data` is empty, stage the current DBs through `restore-stage` (0.9).\n4. Gate: `/api/health` row counts per table match the pre-cutover counts.\n"},{"oldText":"**0.10 Test harness.** `tests/` with pytest. Fixtures build fresh databases in a temp `DATA_DIR` through the migration runner and seed **synthetic** data (no live personal data in the repo). The 48 audit tests are ported as regression tests; each is first run against the unfixed code to confirm it fails.\n","newText":"The cutover is not done without the owner present (OD3).\n"},{"oldText":"**0.11 Health endpoint.** `GET /api/health` (master_admin only) reports: the resolved `DATA_DIR` and whether it is the persistent mount; the migration version of each DB; the age of the last backup; and the secret-key source (environment or file, never the value). The Phase 0 gate uses it to verify HF persistence after a Space restart.\n","newText":"**0.9 Backup and restore (acceptance).** `tools/backup.py` (online backup of `master.db` and every department DB, checksum manifest, keep 30) and `tools/restore.py` (verifies checksums, saves a pre-restore copy, restores). Restore requires the app to be stopped. The app writes its process id to `DATA_DIR/.app.pid` at start and removes it at exit. `restore.py` refuses while that file names a live process. A master-admin-only `POST /api/admin/backup` triggers the same code. Test: back up, change data, restore, compare row counts and checksums.\n"},{"oldText":"**Phase 0 gate:** no user can log in with the factory password; `git ls-files` shows no `.db`, `.key` or personal file; `.dockerignore` excludes them (verified with `docker build` if Docker is available, else by listing the build context); app restarted twice on the same `MPCP_DATA_DIR` keeps data; backup → change → restore test passes.\n","newText":"**Restore on HF**, where the app cannot be stopped from outside: a master_admin uploads or selects a backup through `POST /api/admin/restore-stage`, which verifies checksums and writes it to `DATA_DIR/restore-pending/`. On the next start, before the app serves requests, it detects that folder, saves a pre-restore copy, restores and removes the folder. The steps are written into `MPCP_DEPLOYMENT_GUIDE.md`.\n\n**0.10 Test harness.** `tests/` with pytest. Fixtures build fresh databases in a temp `DATA_DIR` through the migration runner and seed **synthetic** data (no live personal data in the repo). Step 0.5b lands before the port, so the snapshot code runs against runner-built DBs. The 48 audit tests are ported as regression tests, and each is first run against the unfixed code to confirm it fails. Each test carries the phase that fixes it. Tests for later phases are marked `xfail(strict=True)` with a reason naming that phase, so an unexpected pass is also flagged. At the Phase 0 gate, the SEC-01 factory-password test and the DB-01 new-department employee test (fixed by 0.5b) must pass.\n\n**0.11 Health endpoint.** `GET /api/health` (master_admin only) reports: the resolved `DATA_DIR` and the persistence sentinel's id and age (0.5), which show whether the directory survived a restart; per-table row counts per DB (used by the HF cutover gate); the migration version of each DB; the age of the last backup; and the secret-key source (environment or file, never the value). The Phase 0 gate uses it to verify HF persistence after a Space restart.\n\n**Phase 0 gate:** no user can log in with the factory password; `git ls-files` shows no `.db`, `.key` or personal file; `.dockerignore` excludes them (verified with `docker build` if Docker is available, else by listing the build context); app restarted twice on the same `MPCP_DATA_DIR` keeps data; backup → change → restore test passes; restore-stage rejects a non-SQLite file, a file over 50 MB and a checksum mismatch; SEC-01 and DB-01 pass. If OD3 confirms HF is production, `/api/health` after an HF Space restart shows the persistent `DATA_DIR` and data intact.\n"},{"oldText":"**1.1 Migration runner (D13).** `database/migrations/` with numbered Python migrations and a `schema_migrations` table in every DB. The runner runs at startup on `master.db` and every department DB, and on department creation, taking a backup (0.9) first. Each migration runs in one transaction per DB; on error that DB rolls back and startup stops with a clear message. Migration 0001 is the current full schema, including everything in the never-called `init_db()` plus `entry_date` and `status`, so `salesmarketing.db` and new departments become current. `init_db()` and the ad-hoc `_ensure_mpcp_status_columns` are retired. `tools/migrate.py --dry-run <copy-dir>` runs every pending migration against copies of the databases and reports per-DB changes and duplicate pre-check results without touching the originals.\n","newText":"**1.1 Migration runner (D13).** `database/migrations/` with numbered Python migrations and a `schema_migrations` table in every DB. *(Built in Phase 0 step 0.5b.)* The runner runs at startup on `master.db` and every department DB, and on department creation. It takes a backup (0.9) first, **only when at least one migration is pending**, so restarts do not rotate out manual backups. It holds an exclusive file lock (`DATA_DIR/.migrate.lock`) so two processes cannot migrate at once. The app is documented as single-worker until the WSGI change (N8). The runner asserts each DB is not in WAL mode (the default rollback journal is kept), which the cross-file transaction in 1.5 relies on. Each migration runs in one transaction per DB; on error that DB rolls back and startup stops with a clear message. Migration 0001 is the current full schema, including everything in the never-called `init_db()` plus `entry_date` and `status`, so `salesmarketing.db` and new departments become current. `init_db()` and the ad-hoc `_ensure_mpcp_status_columns` are retired. `tools/migrate.py --dry-run <copy-dir>` runs every pending migration against copies of the databases and reports per-DB changes and duplicate pre-check results without touching the originals.\n"},{"oldText":"**1.2 Keys and stable links (D15, D6, D5 prerequisite).** Migration 0002, each step preceded by a duplicate pre-check that aborts and reports instead of merging:\n- `deleted_at`, `deleted_by` on `mps`, `cps`, `employees`.\n","newText":"**1.2 Keys and stable links (D15, D6, D5 prerequisite).** Migration 0003, each step preceded by a duplicate pre-check that aborts and reports instead of merging:\n- `deleted_at`, `deleted_by` on `mps`, `cps`, `employees`. `employees` is rebuilt (copy, drop, rename, inside the migration transaction, ids preserved) because its table-level `UNIQUE` on `emp_code` (app.py:328) cannot become partial any other way. The new partial unique index on `emp_code` applies where `deleted_at IS NULL`, so a soft-deleted or transferred-out code can be reused and a transfer back succeeds.\n- `perf.emp_id` and `perf.cp_id` values of `''` (the current default, app.py:356) become NULL. `write_result()` never writes `''`.\n- **Duplicate pre-check outcome.** `tools/migrate.py --dry-run` is run on copies of every live DB before deploy. Zero duplicates is a precondition of the 1a gate. Any duplicate found goes to the owner (OD11) and is resolved by hand before deploy, never merged automatically. If a duplicate still reaches startup, the runner stops that DB's migration, logs the duplicate rows, and the app refuses to start.\n"},{"oldText":"- `perf.cp_id`, `perf.mp_id`, `perf.period_key` (`<FY>/<BS month number>` for monthly data), backfilled from refs; unique index on `(emp_id, cp_id, period_key)`.\n","newText":"- `perf.cp_id`, `perf.mp_id` and `perf.period_key`, plus a unique index on `(emp_id, cp_id, period_key)`.\n- **Period key.** In Phase 1 every frequency (Daily, Weekly, Fortnightly, Monthly, Quarterly) rolls up to the BS month **of the entry date**, as today. Writes without a date (`perf_api` POST, `import_perf`, `import_perf_simple` rows lacking a date) use the submitted fy and bs_month after validating them. When both a date and fy/bs_month are sent and disagree, the write is rejected with HTTP 400. Key format: `period_key = \"<FY>/M<nn>\"` with nn = 01 (Shrawan) … 12 (Ashadh). Finer keys (`\"<FY>/W<nn>\"` and so on) arrive with the Phase 3 expected-submission calendar under the same unique index.\n- **Backfill rules.** Stored `fy` and `bs_month` are kept exactly as recorded and never silently recomputed. Rows with an `entry_date` whose verified BS month (1.7) differs from the stored month are listed in a `migration_report` table for an owner decision. Rows whose `cp_ref` or `emp_code` does not resolve keep `cp_id`/`emp_id` NULL (allowed by the unique index) and are also listed there. Every department DB is checked; none is assumed empty.\n"},{"oldText":"- CP and MP delete becomes soft delete; hard delete is allowed only for a CP or MP with no performance history, by master_admin, and is audited. Soft-deleted items disappear from entry and master lists but stay resolvable in reports.\n","newText":"- **Department delete** (`department_api` DELETE, app.py:3991) no longer removes the department DB file or its users. It deactivates the department (`active = 0`) and its users. Physical removal is allowed only for a department with zero perf rows, by master_admin, with a typed confirmation and a backup taken in the same request.\n- **Whole-FY deletes:** `perf_bulk_delete_fy` (app.py:2979), `clear_cache` (1267) and `delete_cache` (1288) all delete a whole FY. All three follow the 1.8 whole-FY rule: `fy.delete`, an unlocked FY, a typed confirmation, a backup in the same request and an audit row.\n- **CP delete stops cascading to perf.** The `DELETE FROM perf WHERE cp_ref=…` line in `cp_api` (app.py:1050) is removed.\n- **Row-level perf deletes** (`perf_record` DELETE, `perf_bulk_delete`) require capability `perf.delete` (granted to master_admin and dept_admin by default) on top of the FY lock check. Each deleted row's full values are written to the audit log.\n- **Every delete path becomes a soft delete:** `mp_api` DELETE, `mps_bulk_delete`, `cp_api` DELETE, `cps_bulk_delete`, `employee_api` DELETE and `employees_bulk_delete`. Hard delete is allowed only for an item with no performance history, by master_admin, and is audited. Soft-deleted items disappear from entry and master lists but stay resolvable in reports.\n"},{"oldText":"- Employee import updates the existing row on `emp_code` and keeps its id and assignments, instead of `INSERT OR REPLACE`.\n- MP delete no longer touches the non-existent `superior_mp_id` column.\n","newText":"- **No more `INSERT OR REPLACE` on mps, cps or employees.** Once refs are unique, REPLACE would silently delete the conflicting row. All 8 call sites (app.py lines 703, 904, 933, 997, 1035, 1088, 1541, 1564: create, Excel imports, employee import, Creator publish) become an explicit insert or update by id. A duplicate ref or emp_code is rejected with HTTP 409, or reported per row in imports.\n- Employee import updates the existing row on `emp_code`, keeping its id and assignments.\n- MP delete (single and bulk) no longer touches the non-existent `superior_mp_id` column; cascade links referencing a soft-deleted MP are marked inactive.\n"},{"oldText":"**1.4 Version history and effective-dated assignments.** New tables `mp_versions` and `cp_versions` (full row snapshot, changed_by, changed_at, reason). They are written in the same transaction as every MP or CP change, and seeded with one row per current item. New tables `cp_assignments` and `mp_assignments` (emp_id, responsibility = owner | reviewer | approver, is_primary, valid_from, valid_to) are seeded from the union of `cp_owners` and `emp_cps`. The legacy owner tables stay in sync during Phase 1 so the existing UI keeps working. Weight and structured target fields join the version tables in Phase 2.\n","newText":"**1.4 Version history and effective-dated assignments.** New tables `mp_versions` and `cp_versions` (full row snapshot, changed_by, changed_at, reason). They are written in the same transaction as every MP or CP change, and seeded with one row per current item. New tables `cp_assignments` and `mp_assignments` (emp_id, responsibility = owner | reviewer | approver, is_primary, valid_from, valid_to) are seeded as follows. `cp_owners` ∪ `emp_cps` becomes CP responsibility `owner`, and `mp_owners` ∪ `emp_mps` becomes MP responsibility `owner`, with `is_primary = 0` until OD8 names the primary owner. No reviewer or approver rows are seeded. The legacy owner tables stay in sync during Phase 1 so the existing UI keeps working. Weight and structured target fields join the version tables in Phase 2.\n"},{"oldText":"**1.5 Person registry and transfers.** `master.persons` (global person id, emp_code, current department) is seeded from existing employees. `POST /api/employees/<id>/transfer` (master_admin) attaches the target department DB and, in one SQLite transaction, creates the employee there with the same person id. It closes the source employee's assignments (`valid_to`) and marks them transferred. History stays in the source department and remains reportable. Audited.\n","newText":"**1.5 Person registry and transfers.** `master.persons` (global person id, emp_code, current department) is seeded from existing employees. `POST /api/employees/<id>/transfer` (master_admin) attaches `master.db` and the target department DB to the source connection and, in one SQLite transaction spanning all three files, creates the employee there with the same person id and updates `persons`. This is atomic because all three use the rollback journal, as asserted by the runner. It closes the source employee's assignments (`valid_to`) and marks them transferred. History stays in the source department and remains reportable. The transfer audit row is written through the same connection inside the same transaction (`log_audit(conn=…)`), so it commits or rolls back with the transfer. `log_audit` gains an optional `conn` parameter for any caller already holding a master.db write lock.\n"},{"oldText":"**1.6 Permission service (D2, D3, D17, N6, N7).** `services/permission_service.py` defines capabilities (for example `mpcp.edit`, `assign.manage`, `perf.submit.own`, `perf.submit.any`, `perf.edit`, `fy.lock`, `fy.delete`, `users.manage`, `reports.view`).\n- **System roles:** master_admin, dept_admin, dept_head, management_viewer, staff.\n","newText":"**1.6 Permission service (D2, D3, D17, N6, N7).** `services/permission_service.py` defines capabilities (for example `mpcp.edit`, `assign.manage`, `perf.submit.own`, `perf.submit.any`, `perf.edit`, `perf.delete`, `fy.lock`, `fy.delete`, `users.manage`, `reports.view`).\n- **System roles:** master_admin, dept_admin, dept_head, management_viewer, staff. Existing role values map as follows: `master_admin` → master_admin, `dept_admin` → dept_admin, `moderator` → dept_head (OD6), `user` → staff. `management_viewer` is assigned only by master_admin through user edit. Live data has 2 users, both master_admin.\n- **`tab_permissions` stays for UI tab visibility only.** The server never reads it for authorisation. Capabilities per role are defined in code, and the existing tab editor keeps working.\n"},{"oldText":"- A decorator `@requires(capability)` applies to every route. A test enumerates `app.url_map` and fails if any route lacks a declared capability, so no future route can ship unprotected.\n","newText":"- **Every route carries exactly one of three markers:**\n  - `@requires(capability)`\n  - `@login_only` (any authenticated user, including one flagged `must_change_password`): `/`, `/change_password`, `/api/auth/me`, `/api/samples/<fname>`\n  - `@public`: `/login`, `/logout`, `/static/*`\n\n  A test enumerates `app.url_map` and fails if any route has no marker, so no future route can ship unprotected.\n"},{"oldText":"- **Login:** 5 failed attempts per username lock it for 15 minutes (OD9). Each attempt is audited.\n- **CSRF:** per-session token on all `/admin` form posts. JSON API calls require the `X-Requested-With` header plus `SameSite=Lax`.\n","newText":"- **Login:** 5 failed attempts per username lock it for 15 minutes (OD9). Counters live in `users.failed_logins` / `users.locked_until`. Attempts on unknown usernames go to the `login_attempts` table, keyed by client IP, with the same threshold. Client IP comes from Werkzeug `ProxyFix` with exactly one trusted hop (the HF proxy), set by `MPCP_TRUSTED_PROXIES` (default 0 for local runs). Locks always expire after 15 minutes, so no one can permanently lock out `admin`. A master_admin can clear any lock from the admin panel, and `tools/unlock_user.py <username>` clears one from the server shell. Each attempt is audited.\n- **CSRF:** per-session token on all `/admin` form posts. JSON API calls require the `X-Requested-With` header plus `SameSite=Lax`. In `index.html`, one `apiFetch()` wrapper adds the header, and all 30 `fetch(` calls (only 2 send it today) are routed through it. A test greps `index.html` for any bare `fetch(` outside the wrapper.\n"},{"oldText":"**1.7 Verified Nepali calendar (D8, N2).** `services/calendar_service.py` converts AD↔BS from a month-length data table, not from AD month names. The data source follows OD5. Recommended: the `nepali-datetime` package as the source, after confirming on PyPI that it is maintained and covers BS 2075–2100. Every month boundary for FY 2081-82 to 2083-84 is cross-checked against an official calendar by the owner. FY = BS year starting 1 Shrawan; quarters follow the manual's mapping. `/api/fy_from_date`, `/api/bs_today`, Quick Entry and imports switch to it. Dates outside the data range are rejected, never defaulted. Tests: first and last day of every BS month in three FYs (72 dates) plus 14–17 July of 2024–2027.\n","newText":"**1.7 Verified Nepali calendar (D8, N2).** `services/calendar_service.py` converts AD↔BS from a month-length data table, not from AD month names. The data source follows OD5. Recommended: the `nepali-datetime` package as the source, after confirming on PyPI that it is maintained and covers BS 2075–2100. Every month boundary for FY 2081-82 to 2083-84 is cross-checked against an official calendar by the owner. FY = BS year starting 1 Shrawan; quarters follow the manual's mapping. `/api/fy_from_date`, `/api/bs_today`, Quick Entry and imports switch to it. Dates outside the data range are rejected, never defaulted. Tests: first and last day of every BS month in three FYs (72 dates) plus 14–17 July of 2024–2027. If the package is chosen, it is pinned in `requirements.txt` in this step.\n"},{"oldText":"**1.8 FY lock on every write path (D4).** One `calendar_service.assert_writable(db, fy, user)` is called from the single write helper (1.9) and directly by every path that changes performance data. That covers `perf_api` POST, `perf_record` PUT and DELETE, `perf_quick`, `import_perf`, `import_perf_simple`, `perf_bulk_delete`, `perf_bulk_delete_fy`, `clear_cache` and `delete_cache`.\n","newText":"**1.8 FY lock on every write path (D4).** One `calendar_service.assert_writable(db, fy, user)` is called from the single write helper (1.9) and directly by every path that changes performance data. That covers `perf_api` POST, `perf_record` PUT and DELETE, `perf_quick`, `import_perf`, `import_perf_simple`, `perf_bulk_delete`, `perf_bulk_delete_fy`, `clear_cache` and `delete_cache`.\n- Lock state stays in `perf_cache.locked`, with new columns `locked_by`, `locked_at` and `lock_reason`.\n"},{"oldText":"- Deleting a whole FY needs `fy.delete`, an unlocked year, a fresh backup and a typed confirmation.\n","newText":"- Deleting a whole FY needs `fy.delete`, an unlocked year and a typed confirmation. The endpoint takes its own backup in the same request before deleting, and aborts if that backup fails.\n"},{"oldText":"**1.9 Race-free submission write (D5, part of D9, part of D1).** `services/submission_service.write_result()` validates employee, CP (exists, active, not deleted), assignment (submitter owns the CP, or holds `perf.submit.any`) and FY lock. It then writes inside `BEGIN IMMEDIATE` with `INSERT … ON CONFLICT(emp_id, cp_id, period_key) DO UPDATE`. Mode `add` keeps today's intended \"accumulate daily entries into the month\" behaviour, now atomic. Mode `replace` is a correction; it is honoured when `overwrite` is sent, needs `perf.edit` and is audited with old and new values. Explicit status overrides (C, NC, NA) are stored as given, with NA stored as NA. The C/NC formula itself is unchanged until Phase 2.\n","newText":"**1.9 Race-free submission write (D5, part of D9, part of D1).** `services/submission_service.write_result()` validates employee, CP (exists, active, not deleted), assignment (submitter owns the CP, or holds `perf.submit.any`) and FY lock. It then writes inside `BEGIN IMMEDIATE` with `INSERT … ON CONFLICT(emp_id, cp_id, period_key) DO UPDATE`. Mode `add` keeps today's intended \"accumulate daily entries into the month\" behaviour, now atomic. Mode `replace` is a correction. It applies when `overwrite` is sent, needs `perf.edit` and is audited with old and new values. `overwrite` without `perf.edit` is rejected with HTTP 403 and nothing is written; it never falls back to add mode. Explicit status overrides (C, NC, NA) are stored as given, with NA stored as NA. The C/NC formula itself is unchanged until Phase 2.\n\n**Every perf write path goes through `write_result()`**, so no write bypasses the unique key:\n- `perf_quick` (app.py:1420): add mode, or replace with `overwrite`.\n- `perf_api` POST (app.py:1321): replace when the posted id exists (needs `perf.edit`, else 403), otherwise add.\n- `perf_record` PUT: replace; needs `perf.edit`. If fy, month, employee or CP changes, `assert_writable` runs on both the old and the new FY. If the new key already holds a row, the PUT is rejected with 409.\n- `import_perf` (app.py:2518, `INSERT OR IGNORE`): keeps today's skip-existing behaviour. A row whose key already exists is skipped and reported as \"skipped: exists\", never overwritten.\n- `import_perf_simple` (app.py:3089): replace per row, as today, for importers holding `perf.edit`. For others, a row whose key exists is rejected and reported per row, and new keys are added.\n\nNo `INSERT OR REPLACE` or `INSERT OR IGNORE` on `perf` remains. A test greps app.py for both.\n"},{"oldText":"**1.12 Provisional-scores banner.** Dashboards and reports show \"Scores are provisional until the scoring rules are approved\" until Phase 2 ships. The text is a single constant in `index.html`.\n","newText":"**1.12 Provisional-scores banner.** Dashboards and reports show \"Scores are provisional until the scoring rules are approved\" until Phase 2 ships. The text is a single constant in `index.html`. Removing it is a named task in the Phase 2 gate. The owner sets a target removal date at the checkpoint 1b gate, so the banner cannot quietly become permanent.\n\n**1.13 Hardening found in the CEO review** (checkpoint 1a, except two items: the restore-stage rule ships with 0.9 in Phase 0, and the transfer rule ships in 1b):\n- Every connection sets `PRAGMA busy_timeout = 5000`. A write still blocked after 5 s returns HTTP 503 \"busy, retry\".\n- The global 500 handler returns a generic message plus a request id. The exception and request id go to stderr. It no longer returns `str(e)`.\n- `restore-stage` accepts only files up to 50 MB that start with the SQLite header and match the checksum manifest.\n- Quick Entry and import buttons disable while a request is in flight, so a double click cannot add twice.\n- Transfer to a deactivated department is rejected with 409 (1b).\n- Index `audit_log(ts)`.\n- Every rejection names its reason in the UI (locked FY, closed CP, not the owner, duplicate key), never a generic failure.\n"},{"oldText":"- **1a:** 1.1, 1.2, 1.6, 1.7, 1.8, 1.9, 1.11, 1.12, plus the 1.3 items that need no new tables (soft delete, closed-CP rejection, employee upsert, MP-delete fix).\n- **1b:** 1.4, 1.5, 1.10.\n","newText":"- **1a:** 1.2, 1.3, 1.6, 1.7, 1.8, 1.9, 1.11, 1.12, 1.13 (except the restore-stage and transfer items), plus the 1.10 schema change and `log_audit` extension (old/new value, reason, dept_code) that 1.6, 1.8 and 1.9 audit through. In 1a, ownership checks (1.6, 1.9) read the existing `cp_owners` ∪ `emp_cps` tables.\n- **1b:** 1.4 and 1.5, which switch ownership checks to `cp_assignments`, plus the remaining 1.10 audit call sites (MP/CP versions, assignments, transfers).\n"},{"oldText":"**Phase 1 gate:** all ported audit tests AUTHZ-01…07, LOCK-01/02, CONC-01 (120 of 120 stored), MD-01…06, IMP-03, DB-01/02, CAL-* and HIST-01 (audit part) pass. The route-coverage test passes. A migration run on a copy of the live databases succeeds, with before and after row counts equal. Department isolation tests pass. Results recorded in `MPCP_TEST_RESULTS.md`.\n","newText":"**Department isolation tests** (both gates) use two synthetic departments, A and B. A user of A gets only A's rows from every list endpoint. A user of A gets 403 or 404 when addressing any id from B. The `?dept=` parameter is ignored for non-master users. A master_admin sees B only after switching department.\n\n**Checkpoint 1a gate:** all of these pass, and results are recorded in `MPCP_TEST_RESULTS.md`:\n- AUTHZ-01…07, LOCK-01/02, MD-01…06, IMP-03, DB-01/02 and CAL-*.\n- CONC-01: 12 concurrent add-mode submissions of 10 for the same employee, CP and month leave **exactly one row with total = 120**.\n- Route-coverage test, `apiFetch` grep test, perf-REPLACE grep test and department isolation tests.\n- Staff read-scope test: a staff user linked to employee E reads only E's perf rows from `/api/perf`, analytics and exports (OD6 default).\n- Perf-delete test: a staff user gets 403 on all three perf delete paths, and an allowed delete writes the old row values to the audit log.\n- Department-delete test: deleting a department with perf rows deactivates it, and its DB file still exists.\n- 1.13 tests: a write blocked past busy_timeout returns 503; a forced 500 response body contains no exception text and carries a request id.\n- Migrations 0003+ dry-run on a copy of the live databases, then applied to a second copy, with before and after row counts equal per table.\n\n**Checkpoint 1b gate:** all of these pass, and results are recorded in `MPCP_TEST_RESULTS.md`:\n- HIST-01 (a CP target change writes a `cp_versions` row and an audit row with old and new values).\n- Assignment effective dates: a closed assignment no longer authorises submission for later periods.\n- Transfer test: an employee moves A→B with the same person id. A's history is still reported. A failure mid-transfer leaves all three DBs unchanged. A transfer to a deactivated department returns 409.\n- Department isolation tests re-run.\n"},{"oldText":"| OD2 | Purge secrets and personal files from git history and force-push, or rotate only | Purge if the repo is or was public; otherwise rotate only |\n| OD3 | Is the HF Space the production deployment, with persistent storage on? Who sets its secrets? | Owner confirms |\n","newText":"| OD2 | Purge secrets and personal files from git history (GitHub and HF Space) and force-push, or rotate only | Purge regardless. Employee personal data (photo, named workbooks) and the signing key were committed, and repo visibility is unverified, so assume exposure. Rotating the key does not remove personal data from history. |\n| OD3 | Is the HF Space the production deployment, with persistent storage on? Who sets its secrets? **Must be resolved before Phase 0 starts.** | Owner confirms |\n"},{"oldText":"| OD9 | Session lifetime and login lockout | 12 h; 5 tries, then 15 min lock |\n\n","newText":"| OD9 | Session lifetime and login lockout | 12 h; 5 tries, then 15 min lock |\n| OD10 | Are `admin.db` and `scm.db` obsolete? Does `Compiled_MPCP_Upload.xlsx` contain real employee data? | Preserve in backup; keep untracked |\n| OD11 | How to resolve any duplicate refs, emp_codes or perf keys the dry run finds | Owner decides per row; none found in the audited copies |\n\n\n"}]} -->


### CEO review — Step 0 (mode: SELECTIVE EXPANSION, autoplan override)

**System audit.** Branch `main`, HEAD `70d212a`. `origin/main` is 2 commits ahead (`546d221`, `17a9dc7`, 2026-06-23, "Add files via upload", `index.html` only: combobox fix). The local working `index.html` already contains that fix (`_comboPendingPick` / `creatorComboOnBlur` present, 7 hits). There is an old stash `stash@{0}` (WIP on `8e28a0d`), holding only `data/admin.db` and `data/master.db` binaries. TODO/FIXME markers exist only in `app.py`, `BACKUP/` and the manual. No CLAUDE.md, TODOS.md or design doc exists.

**0A Premise table**

| # | Premise | Receipt | Verdict |
|---|---|---|---|
| P1 | All 22 audit defects are still present | `cmp` of app.py, index.html and 3 DBs against audited copies: identical [measured] | verified |
| P2 | Live `perf` is empty, so re-keying is cheap now | logistics.db `perf` count 0 [measured: read-only copy] | verified |
| P3 | Accumulating entries into a month is an intended feature | commit `1612c5b` "accumulate perf entries"; `perf_quick` accumulation block app.py ~1405 | verified (intent); actual daily-entry usage unverified |
| P4 | Department isolation already holds server-side | audit test AUTHZ-03 pass; `get_db` app.py:298 | verified |
| P5 | `nepali-datetime` exists on PyPI and covers BS 2075–2100 | none | **unverified** |
| P6 | The HF Space is the production deployment with persistent storage | none | **unverified** |
| P7 | The local working tree is a superset of `origin/main` | grep of remote fix in local index.html, 7 hits | verified |
| P8 | Only 17 handlers check a role | `require_role(` call sites app.py:3918–4962 | verified |
| P9 | Phase 1 takes 3–4 weeks | estimate | estimate |
| P10 | No real users enter performance data yet, so the plan can change entry behaviour freely | 0 perf rows; but the audit log shows 24 LOGIN events from 2 accounts | partially verified |

unverified=2. The real problem is trust: management cannot rely on any figure the app produces. The plan targets trust directly: the integrity of identities, history, permissions and dates. Scoring correctness, the visible symptom, waits for Phase 2. **Do-nothing cost** is low today (0 perf rows) and grows with every month of entries recorded under the wrong month, status and permissions. Recommendation (non-blocking): do not start live data entry until the Phase 1 gate.

**0B Existing code leverage**

| Sub-problem | Existing code | Plan reuses? |
|---|---|---|
| Role checks | `require_role` app.py:3935 | Yes, generalised into `permission_service` |
| Staff read scope | `perf_emp_filter` app.py:3942 (defined, never called) | Yes, becomes the read-scope filter |
| Audit trail | `log_audit` app.py:67, `audit_log` table | Yes, extended |
| Schema migrations | `_migrate` inside never-called `init_db` app.py:404; `_ensure_mpcp_status_columns` app.py:1489 | Yes, folded into migration 0001 |
| FY lock check | `perf_quick` lock query; `perf_cache.locked` | Yes, generalised to `assert_writable` |
| UI tab visibility | `tab_permissions` table + UI | Kept for display only |
| Password hashing | PBKDF2 `hash_password` / `verify_password` app.py:85 | Kept |
| Backup | none; stdlib `sqlite3.Connection.backup` | stdlib |
| BS calendar | `BS_MONTHS`, `BS_Q` constants app.py:~258 | Constants kept; conversion replaced |

Nothing is rebuilt; every new service wraps or generalises an existing helper.

**0C Dream state**

```
CURRENT STATE                      THIS PLAN (Phase 0+1)                 12-MONTH IDEAL
Open API, any user edits/deletes   Every route capability-checked        Role + responsibility model,
history; wrong BS months; FY lock  Verified BS calendar; lock on all     approval workflow, CAPA loop,
partial; lost updates; secrets in  writes; atomic upsert; stable ids;    one scoring engine, management
git; history keyed by text refs    versions + audit; secrets out; backup  dashboards trusted for decisions
```

The plan moves toward the ideal without blocking it: approver and reviewer assignments are modelled now and used in Phase 3.

**0D Alternatives** (auto-decided)

| Option | Effort | Risk | Note |
|---|---|---|---|
| A) Plan as written: Phase 0 then one Phase 1 gate | L | medium | Complete; one long branch |
| B) Same scope, Phase 1 split into checkpoints 1a (migrations, keys, permissions, calendar, FY lock, atomic write, Creator crash fixes) and 1b (versions, assignments, persons/transfers, audit service), each with its own test gate and merge | L | low | Same coverage; shorter-lived branches; P0 fixes land sooner |
| C) Unify all departments into one DB now | XL | high | Rewrites ~300 queries; reversible only at high cost |

Decision: **B** (TASTE, P6 bias toward action + P5 explicit). Same scope and coverage as A, but P0 security and integrity fixes merge 1–2 weeks earlier. C rejected (P3 pragmatic; risk doc §3).

**0F/0G Hold checks and cherry-picks**

- Complexity: Phase 1 touches more than 8 files and adds 4 services. That is justified by the user's explicit requirements (§6–8 of the master prompt); no service is speculative.
- Minimum change set: every Phase 1 item maps to a P0/P1 defect or an explicit requirement. Nothing is deferrable without failing a stated acceptance criterion.

| # | Candidate | Effort | Risk | Decision | Principle |
|---|---|---|---|---|---|
| E1 | UI banner "Scores are provisional until scoring rules are approved" on dashboards and reports | S | low | ACCEPTED | P2 (blast radius `index.html`, <1 day) |
| E2 | `GET /api/health` (master_admin): data dir path and whether it is persistent, migration versions per DB, last backup age, key source (env/file, never the value) | S | low | ACCEPTED | P2; directly verifies Phase 0 gate |
| E3 | `tools/migrate.py --dry-run` against a copy of live DBs, reporting per-DB changes and duplicate pre-check results | S | low | ACCEPTED | P2; directly serves the Phase 1 gate |
| E4 | Admin "security status" UI panel | M | low | DEFERRED to TODOS.md | P3; E2 covers the need |
| E5 | Automatic scheduled daily backup | M | medium (multi-worker later) | DEFERRED to TODOS.md | P3; manual and pre-migration backups meet the criteria |
| E6 | Audit log viewer with entity/department filters | M | low | DEFERRED to TODOS.md (Phase 3) | P3 |
| E7 | Pull `origin/main` and reconcile before branching | S | low | ACCEPTED (amends step 0.1) | P1; avoids a guaranteed conflict |

**0I Temporal interrogation**

```
HOUR 1   Branch + snapshot commit + backup; .gitignore; config.py. Must know: remote is 2 commits ahead.
HOUR 2-3 Migration runner + 0001 baseline. Ambiguity: 0001 must be a no-op on logistics.db but add
         columns to salesmarketing.db; test both.
HOUR 4-5 Permission decorator on 103 routes. Surprise: the /admin form routes render HTML, so a
         403 must render the admin page with a message, not JSON.
HOUR 6+  Tests. They will wish they had synthetic fixtures for 2 departments and 5 roles from day 1.
```

Human team: ~5–6 weeks for Phase 0+1. CC + gstack: ~1–1.5 weeks of sessions plus owner verification time (calendar dates, HF settings).

<!-- autoplan-accepted:ceo -->
- Step 0.1 branches from local `main`, commits the working tree snapshot, then merges `origin/main` resolving `index.html` to the local version only after a per-hunk check proves every remote hunk present locally; on any missing hunk it stops and shows it to the owner; `stash@{0}` untouched; nothing pushed. Verify: `git diff 70d212a origin/main -- index.html > remote.patch` then `git apply --reverse --check remote.patch` succeeds against the branch's index.html; `git log --oneline fix/phase-0-1` shows the snapshot and merge commits.
- Step 0.11 `GET /api/health`, master_admin only, reports DATA_DIR and persistence, per-DB migration version, last backup age and key source, never the key value. Verify: role test (non-master gets 403); response contains no secret material; used in the Phase 0 gate after a restart.
- Step 1.1 (dry-run flag of the runner built in 0.5b) `tools/migrate.py --dry-run <copy-dir>` runs pending migrations on copies only and reports per-DB changes and duplicate pre-checks. Verify: originals' checksums unchanged after a dry run; report lists salesmarketing.db column additions.
- Step 1.12 provisional-scores banner on dashboards and reports until Phase 2, single constant in index.html. Verify: manual check on dashboard and each report tab.
- Phase 1 lands as checkpoints 1a (1.2, 1.3, 1.6, 1.7, 1.8, 1.9, 1.11, 1.12, 1.10 schema and log_audit extension) and 1b (1.4, 1.5, remaining 1.10 call sites), each with its own written test gate and merge; scope unchanged. The migration runner core moves to Phase 0 step 0.5b.
- Spec-review fixes (iteration 1, all accepted): 0.2 backs up HEAD-only and stash DBs; 0.3 explicit file lists; Phase 0 re-estimated to 4–6 days; runner backs up only when migrations are pending, takes a file lock and asserts non-WAL journals; period_key rolls all frequencies up to the BS month in Phase 1; backfill keeps stored months and reports mismatches and unresolvable rows in `migration_report`; every delete path (6 named) is soft; all 8 `INSERT OR REPLACE` sites on mps/cps/employees become explicit insert/update with 409 on duplicates; role mapping table and tab_permissions as UI-only; lockout counters in users and login_attempts; one apiFetch wrapper for all 30 fetch calls; FY lock columns on perf_cache; FY delete takes its own backup; overwrite without perf.edit returns 403; restore checks `.app.pid`; transfer transaction spans three attached DBs; nepali-datetime pinned in 1.7; banner removal is a Phase 2 gate task; CONC-01 asserts one row with total 120; isolation tests defined. Verify: each item is present in the Implementation plan text.
- Spec-review fixes (iteration 2, all accepted): history purge runs on a fresh mirror clone, stash exported first, branch rebased onto purged main; migration 0001 is idempotent (CREATE IF NOT EXISTS plus missing-column ALTERs); versions pinned (Werkzeug 3.1.6, huggingface_hub 1.18.0); HF restore via staged `restore-pending/` folder applied at next start; ported tests carry their fixing phase and are xfail(strict) until then, with SEC-01 and DB-01 required at the Phase 0 gate; Phase 0 gate includes the /api/health check after an HF restart when OD3 confirms HF; period key uses the BS month of the entry date; department delete deactivates instead of removing files; perf deletes need `perf.delete` and audit old values; explicit route markers (superseded in iteration 3 by the three-marker rule below); lockout uses ProxyFix with configured trusted hops, locks always expire, master_admin can clear locks in the UI or via `tools/unlock_user.py`; every perf write path (lines 1321, 1420, 2518, 3089 and PUT) goes through `write_result()`, with a grep test forbidding REPLACE/IGNORE on perf; 1a gate adds staff read-scope, perf-delete and department-delete tests. Verify: each item is present in the Implementation plan text and each named test exists in tests/.
- Spec-review fixes (iteration 3, all accepted; loop at its 3-launch cap, fixes verified against the plan text, not re-reviewed): HF data cutover with row-count gate before the first sync without data/; MPCP_DATA_DIR required in containers plus a persistence sentinel reported by /api/health; scm.db fallback removed (master_admin without department gets 400; no DB opened unauthenticated); OD2 covers the HF Space repo history; migrations declare target master or department with per-DB tracking; employees rebuilt with a partial unique emp_code index; '' emp_id/cp_id become NULL; dry-run duplicate check is a 1a precondition with OD11 for resolution; dateless writes use validated fy/bs_month and disagreement returns 400; three whole-FY delete endpoints share the fy.delete rule; CP delete no longer cascades to perf; three route markers (@requires, @login_only for / /change_password /api/auth/me /api/samples, @public for /login /logout /static); perf_api POST replace and perf_record PUT need perf.edit, PUT checks both FYs and returns 409 on key collision; import_perf keeps skip-existing semantics; import_perf_simple replaces only for perf.edit holders; transfer audit written via log_audit(conn=…) inside the transfer transaction. Verify: each item is present in the Implementation plan text.
- CEO-voice and review-section items (all accepted): OD2 default is purge regardless (GitHub and HF history); OD3 must be resolved before Phase 0 starts; both live master_admin accounts flagged must_change_password; scoring policy drafted in parallel and signed off before 1b, with period_key revisited before 1b merges if period semantics change; "Why SQLite stays" stated, Postgres costed with OD4 at the Phase 2 gate; adoption measure tracked (one department records a real month in-app after 1a), not a gate; banner removal date set at the 1b gate; step 1.13: busy_timeout 5 s then 503, generic 500 with request id, restore-stage ≤ 50 MB with SQLite header and checksum check, submit buttons disabled in flight, transfer to a deactivated department returns 409, audit_log(ts) index, named rejection reasons in the UI. Verify: each item is present in the Implementation plan text; tests exist for busy 503, the 500 body containing no exception text, restore-stage rejection, and transfer to an inactive department.
- Close-verification fixes: 1.13 belongs to checkpoint 1a, except the restore-stage rule (Phase 0, tested at the Phase 0 gate) and the transfer rule (1b, tested at the 1b gate); 1a gate lists the busy-503 and generic-500 tests; `perf.delete` is in the 1.6 capability list. Verify: these appear in the checkpoint list and the three gates.
<!-- /autoplan-accepted:ceo -->

### CEO review — Spec Review Loop result

3 launches (cap reached). Scores 5 → 6 → 6. Issues: 26 + 16 + 15 = 57 found. 42 were confirmed fixed by later iterations. For the final 15, **issues verified: 15 of 15** against the amended text; **spec not re-verified** by a reviewer. Scope passed in iterations 2 and 3. Metrics persisted to `analytics/spec-review.jsonl`. 0H document approval auto-decided A (decision 13).

### CEO review — dual voices

- **Claude CEO subagent:** completed. INPUT hash `f8c2e97e…` matches the snapshot. The subagent also read the live DBs read-only, which the dispatch did not forbid. Nothing was modified.
- **Codex:** not installed. Outside coverage unavailable. Tag: **[single-model]**.

```
CEO DUAL VOICES — CONSENSUS TABLE:
  Dimension                              Claude                 Codex  Consensus
  1. Premises valid?                     Partly (F3, F4, F5)    N/A    N/A
  2. Right problem to solve?             Reframe (F1)           N/A    N/A
  3. Scope calibration correct?          Over-built (F1, F9)    N/A    N/A
  4. Alternatives sufficiently explored? No (F2/F10, F11, F12)  N/A    N/A
  5. Competitive/market risks covered?   No (F13 Excel)         N/A    N/A
  6. 6-month trajectory sound?           Risk (F7, F8)          N/A    N/A
Outside voice unavailable: all consensus cells N/A. Single-voice criticals flagged: F1, F2.
```

| Finding | Severity | Disposition | Principle |
|---|---|---|---|
| F1 Phase 1 protects history that does not exist yet; defer 1.4/1.5 and the backfill machinery | Critical | **TASTE → final gate (TD-B).** The owner's brief explicitly requires versioning, effective dates and transfers in Phase 1 (§6C), so the user's direction stands unless they choose otherwise | User direction; P1 |
| F2/F10 Unify the DB now while it is empty (OD4) | Critical | **TASTE → final gate (TD-A).** The brief says "evaluate … do not migrate immediately; first document". The risk doc documents both options. The decision is now surfaced, not deferred to Phase 2 | P3 vs P1; user direction |
| F3 State the data volume; scale the ceremony down | High | Accepted: volume stated in Scope ("Why SQLite stays"). The ceremony stays, because the gates are cheap at zero rows | P5 |
| F4 OD3 is load-bearing; resolve it before Phase 0; consider a VM host | High | Accepted in part: OD3 is marked "resolve before Phase 0 starts" (decision 15). The hosting alternative goes to the final gate (TD-C) | P6 |
| F5 Assume exposure; purge regardless | High | Accepted: OD2 default changed to purge GitHub and HF history | P1 |
| F6 Owner signs off calendar dates before code depends on them | Medium | Already in 1.7 (owner cross-check). No change | — |
| F7 Get scoring policy before freezing the `perf` schema | High | Accepted: policy drafted in parallel and signed off before 1b; `period_key` revisited before 1b merges | P1 |
| F8 Banner becomes permanent | Medium | Accepted: owner sets a removal date at the 1b gate | P5 |
| F9 Ceremony disproportionate | Medium | Rejected: the tests the reviewer would keep are the same ones the gates require. The others cost minutes at zero rows | P1 |
| F11 Document why SQLite stays | Medium | Accepted (Scope). Postgres is costed with OD4 at the Phase 2 gate | P5 |
| F12 Buy vs build | Medium | Deferred: outside this plan's blast radius; noted in NOT in scope | P3 |
| F13 Excel is the real system; measure adoption | Medium | Accepted as a tracked measure, not a gate | P6 |
| Note: per-hunk check may give a false stop | Medium | Already handled: "stop and show the owner" is the manual review | — |
| Note: force password change for both live master_admins | Medium | Accepted (0.6) | P1 |

### CEO Review Sections

**Current scope.** Mode SELECTIVE EXPANSION (autoplan override).
- **Accepted:** E1, E2, E3, E7, the 1a/1b split, 57 spec-review fixes, and CEO-voice fixes F3, F5, F7, F8, F11, F13 plus the master_admin flag.
- **Deferred:** E4, E5, E6, F12.
- **Rejected:** F9.
- **Pending at the gate:** TD-A (unify DB), TD-B (defer 1.4/1.5), TD-C (host).

**Section 1 — Architecture.**

```
 browser (index.html) ──apiFetch(X-Requested-With)──► Flask app.py
                                                        │  @requires / @login_only / @public
                                                        ▼
                         services/permission_service ─── capabilities(role) + assignments
                         services/calendar_service ───── BS table (nepali-datetime), assert_writable
                         services/submission_service ─── write_result(): BEGIN IMMEDIATE upsert
                         services/audit_service (log_audit conn=…)
                         database/connection ── get_db(dept) ─► DATA_DIR/{dept}.db (rollback journal)
                         database/migrations ─ runner (.migrate.lock, pending-only backup) ─► master.db
                         tools/ backup · restore · migrate --dry-run · unlock_user
 GitHub main ─► Action (huggingface_hub 1.18.0 upload_folder, ignore data/) ─► HF Space (MPCP_DATA_DIR=/data)
```

Coupling: routes depend on services, and services depend on `database/connection`. No service imports a route. Single points of failure: the single worker process and the `/data` volume, both accepted at this size. Security boundary: every route carries a marker and the coverage test enforces it. Rollback: the branch is unmerged until each gate passes. Migrations are additive except the `employees` rebuild, which is covered by the pre-migration backup. Restore takes about 5 minutes locally; on HF it is the restore-stage path plus one restart. Value test for process artifacts:
- `MPCP_TEST_RESULTS.md`: the user requested it; it is consumed at each gate and retires when CI exists.
- `migration_report`: consumed by the owner's backfill decisions; it retires after Phase 1.

Findings: TD-A (architecture choice) sits at the gate. No other issues.

**Section 2 — Error & Rescue Map** (implementation-ready).

```
 METHOD/CODEPATH              | WHAT CAN GO WRONG                  | EXCEPTION CLASS
 runner.migrate(db)           | duplicate key on unique index      | sqlite3.IntegrityError
                              | DB locked by another process       | sqlite3.OperationalError
                              | WAL journal detected               | MigrationPreconditionError
 write_result()               | FY locked                          | PeriodLockedError
                              | CP closed / deleted / not owned    | SubmissionRejected
                              | concurrent writer                  | sqlite3.OperationalError (busy)
 transfer()                   | target emp_code exists             | sqlite3.IntegrityError
 backup()/restore()           | disk full / checksum mismatch      | OSError / ChecksumError
 calendar.to_bs(date)         | date outside table                 | DateOutOfRange
 login()                      | locked account                     | AccountLocked
 log_audit()                  | master.db locked                   | sqlite3.OperationalError

 EXCEPTION CLASS              | RESCUED? | RESCUE ACTION                            | USER SEES
 IntegrityError (migration)   | Y        | rollback DB, log rows, refuse start      | ops: startup error
 OperationalError (migration) | Y        | wait on .migrate.lock (30 s), then fail  | ops: startup error
 MigrationPreconditionError   | Y        | refuse start with message                | ops: startup error
 PeriodLockedError            | Y        | 403 + message naming the FY              | "FY 2083-84 is locked"
 SubmissionRejected           | Y        | 400/403 with reason                      | specific reason
 OperationalError (busy)      | Y        | sqlite busy_timeout 5 s, then 503        | "busy, retry"
 IntegrityError (transfer)    | Y        | whole txn rolls back, 409                | "code exists in target"
 OSError/ChecksumError        | Y        | abort, keep originals, 500 with reason   | "backup failed: …"
 DateOutOfRange               | Y        | 400                                      | "date outside calendar"
 AccountLocked                | Y        | login page message with unlock time      | "locked until hh:mm"
 OperationalError (audit)     | Y        | conn=… inside txn; else stderr + 500     | write fails loudly
```

Gap found and accepted: `sqlite busy_timeout` was not stated. Added to the accepted block (5 s, then 503). The 500 handler that leaks `str(e)` (audit item) is replaced in 1.6 by a generic message plus a logged request id. That is also added to the accepted block.

**Section 3 — Security & Threat Model.**

| Threat | Likelihood | Impact | Mitigated? |
|---|---|---|---|
| Leaked signing key forging sessions | High | High | Yes: rotation (0.5) plus purge (0.4) |
| Personal data in git history | High | High | Yes if OD2 approved (default now purge) |
| Privilege escalation via user admin | High | High | Yes (1.6 escalation fixes; AUTHZ-04/05) |
| IDOR across departments | Med | High | Yes (isolation tests) |
| Brute-force login | Med | Med | Yes (lockout, ProxyFix, expiring locks) |
| CSRF on admin forms | Med | Med | Yes (token, SameSite, apiFetch header) |
| Restore-stage upload abused | Low | High | master_admin only, checksum manifest required; added: max size 50 MB and SQLite header check |
| Supply chain (`nepali-datetime`) | Low | Med | Pinned; verified on PyPI first |
| SQL injection | Low | High | Parameterised queries throughout; migration DDL uses no user input |

**Section 4 — Data Flow & Interaction Edge Cases.**

```
INPUT(form/import) → VALIDATE(emp, CP active+owned, FY writable, date↔month) → KEY(period_key)
  → BEGIN IMMEDIATE → UPSERT(add|replace) → AUDIT(conn) → COMMIT → JSON
shadow: nil emp/CP → 400 · '' ids → rejected · date outside table → 400 · locked FY → 403
        dup key on PUT → 409 · busy → 503 after 5 s · import row error → per-row report, others continue
```

Async ordering. Invariant: the sum of all add-mode submissions equals the stored total. Two writers W1 and W2:
- Under `BEGIN IMMEDIATE`, W2 blocks until W1 commits, then reads the committed total. Order W1→W2 and W2→W1 both give 20.
- The violating schedule (both read 10, both write 20) is prevented by the RESERVED lock that `BEGIN IMMEDIATE` takes before the read.
- Regression proof: CONC-01 (12 threads) plus a two-connection test with a forced pause between read and write.

| Interaction | Edge case | Handled? | How |
|---|---|---|---|
| Quick Entry save | double-click | Yes | add mode adds twice. **Gap:** a client-side disable-on-submit was added to the accepted block |
| Import | re-upload same file | Yes | import_perf skips existing keys; import_perf_simple replace is idempotent |
| FY delete | stale confirm page | Yes | typed confirmation re-checked server-side |
| Transfer | target dept deactivated | Gap → accepted: reject with 409 |

**Section 5 — Code Quality.** The plan moves duplicated rules into one place each: FY lock in 10 places → `assert_writable`; 5 perf write paths → `write_result()`; 3 calendar users → `calendar_service`. That is good DRY. No new method should branch more than 5 times; `write_result()` risks it and splits into validate / key / persist. Over-engineering check: `persons` plus transfer is the one item the CEO voice questioned (TD-B). Under-engineering: busy_timeout, the double submit and the transfer to an inactive department, all fixed above.

**Section 6 — Tests.**

```
NEW                             TYPE         HAPPY            FAILURE                    EDGE
migration runner / 0001-0003    integration  stale→current    dup key aborts             empty DB, '' ids
permission markers              integration  allowed 200      403 per role               unmarked route fails test
write_result add/replace        integration  totals           locked FY, not owner       12-thread CONC-01, busy
calendar                        unit         72 boundaries    out-of-range 400           14–17 July 2024–27
backup/restore/restore-stage    integration  round-trip       checksum mismatch          app running (pid)
transfer                        integration  A→B same person  mid-txn failure rollback   target inactive
lockout                         integration  unlock after 15m 5 failures lock            unknown user per IP
health                          integration  fields present   non-master 403             no secret in body
```

The 2am-Friday test is CONC-01 plus the migration dry run on live copies. The hostile test enumerates every route as a staff user and expects 403 everywhere except staff capabilities. Flakiness risk: the lockout expiry test uses an injected clock. Pyramid: integration-heavy by design, because the defects are integration defects. `no_claim` for the suite: HF platform behaviour is not proven by local tests; it is covered by the cutover gate.

**Section 7 — Performance.** Data is tiny (38 employees). New indexes:
- the unique index on `perf(emp_id, cp_id, period_key)`;
- partial unique indexes on refs;
- needed: an index on `audit_log(ts)` for the viewer, added to the accepted block.

Slow paths:
1. Startup migration across N department DBs: linear, under 1 s each.
2. Backup on FY delete: a few MB.
3. Health row counts: one count per table.

No N+1 is introduced. Existing N+1 in `enrich_emp` is noted, not in scope.

**Section 8 — Observability.**
- Logs: structured stderr line per write (`user`, `dept`, `cp_id`, `period_key`, `mode`, `result`) and per migration step; request id on 500s.
- Metric: `/api/health` (migration versions, sentinel age, backup age, row counts).
- Alerts: none possible on HF free tier. The deployment guide's daily check reads `/api/health`.
- Runbooks in `MPCP_DEPLOYMENT_GUIDE.md`: startup refused (duplicates/WAL), restore, unlock user, HF cutover.
- Debuggability: the audit log plus versions reconstruct any change after 3 weeks.

**Section 9 — Deployment & Rollout.**

```
0.1 branch ─► 0.2 backup ─► 0.3 untrack ─► [OD2] 0.4 purge (mirror) ─► 0.5–0.11 code ─► Phase 0 gate
 ─► [OD3] HF cutover (owner present): export → deploy MPCP_DATA_DIR=/data → stage if empty → row-count gate
 ─► 1a code ─► dry-run on live copies (zero dups) ─► 1a gate ─► merge/deploy ─► 1b ─► 1b gate ─► merge/deploy
Rollback: redeploy previous image + restore-stage pre-deploy backup (data) — additive migrations keep old code runnable
```

Old and new code running together is not possible (single worker). Post-deploy check, first 5 minutes: `/api/health` versions and row counts match, a login works, and a Quick Entry save on a test CP works.

**Section 10 — Long-term trajectory.** Reversibility 4/5: migrations are additive, apart from the `employees` rebuild. History purge is 1/5, a one-way door gated by OD2. Debt introduced:
- legacy owner tables kept in sync (retire in Phase 2);
- the provisional banner (dated);
- single-worker constraint (N8).

The plan supports Phases 2–4: assignments carry reviewer and approver, and `period_key` extends to finer frequencies. Retrospective: no rejected expansion is load-bearing. TD-A is the decision with the largest 12-month effect.

**Section 11 — Design & UX** (UI scope: banner, apiFetch, must-change-password flow, lockout message, admin unlock, FY delete confirm).

```
login ──locked?──► "locked until hh:mm"      login ok ──flagged?──► /change_password ──► /
/ ─► dashboard [banner: provisional] ─► Quick Entry ─► save ─► ok | 403 locked FY | 400 reason
admin ─► users ─► unlock · FY ─► delete ─► typed confirm ─► backup ─► done | backup failed
```

| Feature | Loading | Empty | Error | Success | Partial |
|---|---|---|---|---|---|
| Quick Entry | existing toast | n/a | reason text | toast | n/a |
| Import | existing | "0 rows" | per-row | count | per-row report |
| FY delete | spinner | n/a | backup failed | done | n/a |

Gap accepted: error messages must name the reason (locked FY, closed CP, not owner), not a generic failure. Recommend /plan-design-review (Phase 2 runs next in this pipeline).

### Required outputs (CEO)

**NOT in scope:**
- Deferred: E4 security panel, E5 scheduled backup, E6 audit viewer (Phase 3), F12 buy-vs-build analysis, N8 WSGI, N+1 in `enrich_emp`.
- Rejected: F9 (cutting ceremony).
- Phase 2+ items as listed in the plan.

**What already exists:** see 0B: `require_role`, `perf_emp_filter`, `log_audit`, `_migrate`, the FY lock query, `tab_permissions` and PBKDF2 are all reused.

**Dream state delta:** after this plan, data, identities and permissions are trustworthy. Still missing versus the 12-month ideal: one scoring engine, approval workflow, CAPA and management dashboards (Phases 2–4).

**Failure Modes Registry**

```
 CODEPATH          | FAILURE MODE               | RESCUED? | TEST?     | USER SEES?            | LOGGED?
 runner            | duplicate on index         | Y        | Y (0003)  | ops startup error     | Y
 runner            | concurrent start           | Y        | Y         | none (waits)          | Y
 write_result      | lost update                | Y        | Y CONC-01 | correct total         | Y
 write_result      | locked FY                  | Y        | Y LOCK    | 403 named FY          | Y
 transfer          | mid-txn crash              | Y        | Y         | 500, nothing changed  | Y
 HF cutover        | empty /data on boot        | Y        | gate      | owner-run check       | Y
 restore-stage     | bad file                   | Y        | Y         | 400                   | Y
 audit             | lock contention            | Y        | Y         | 500 not silent        | Y
 calendar          | wrong month data           | partial  | Y 72 dates| wrong month if table wrong | n/a → owner sign-off
```

0 CRITICAL GAPS (no row has rescued=N, test=N and silent).

**Reality rows**
- REALITY: premise-table finding unverified=2 (P5 nepali-datetime coverage, P6 HF production) PHASE_0_AND_PHASE_1_IMPLEMENTATION_PLAN.md:230-239
- REALITY: already-done pass origin/main has 2 commits (2026-06-23) touching only index.html, none after the ask date; none address a planned fix app.py:1
- REALITY: surface-check pass 11 named routes verified in app.py (e.g. /api/perf/quick, /api/cache/<fy>/lock, /admin/users/<uid2>/reset) app.py:1333
- REALITY: binding-decisions pass gstack-decision-search returned no recorded decisions; no `## Binding decisions` in plan app.py:1
- REALITY: numbers pass 0 perf rows and 38 employees [measured: DATABASE_AND_DATA_MIGRATION_RISK.md:10]; 30 fetch calls [measured: `grep -c "fetch(" index.html`]; 8 mps/cps/employees REPLACE sites [measured: app.py:703]; 3 perf REPLACE sites [measured: app.py:1321]; 103 routes [measured: app.py:688-4960]; durations tagged [estimated]
- REALITY: deferred-asks pass no linked issue app.py:1
- REALITY: pr-count finding no ship-policy file (default one PR per wave); plan merges 3 times (Phase 0, 1a, 1b), each an extra review queue cost accepted for earlier P0 delivery app.py:1

**Completion Summary**

```
  +====================================================================+
  |            MEGA PLAN REVIEW — COMPLETION SUMMARY                   |
  +====================================================================+
  | Mode selected        | SELECTIVE EXPANSION                         |
  | System Audit         | remote 2 ahead; old stash; 0 perf rows      |
  | Step 0               | mode + 1a/1b split + E1,E2,E3,E7            |
  | Section 1  (Arch)    | 1 issue (TD-A at gate)                      |
  | Section 2  (Errors)  | 11 error paths mapped, 2 GAPS (fixed)       |
  | Section 3  (Security)| 9 threats, 4 High severity, all mitigated   |
  | Section 4  (Data/UX) | 4 edge cases mapped, 2 unhandled (fixed)    |
  | Section 5  (Quality) | 1 issue (write_result split)                |
  | Section 6  (Tests)   | Diagram produced, 0 gaps                    |
  | Section 7  (Perf)    | 1 issue (audit_log index)                   |
  | Section 8  (Observ)  | 1 gap (request id on 500, fixed)            |
  | Section 9  (Deploy)  | 2 risks flagged (HF cutover, purge)         |
  | Section 10 (Future)  | Reversibility: 4/5, debt items: 3           |
  | Section 11 (Design)  | 1 issue (named error reasons)               |
  +--------------------------------------------------------------------+
  | NOT in scope         | written (7 items)                           |
  | What already exists  | written                                     |
  | Dream state delta    | written                                     |
  | Error/rescue registry| 11 rows, 0 CRITICAL GAPS                    |
  | Failure modes        | 9 total, 0 CRITICAL GAPS                    |
  | TODOS.md updates     | 4 items proposed (held until plan approval) |
  | Scope proposals      | 7 proposed, 4 accepted                      |
  | CEO plan             | written                                     |
  | Outside voice        | codex unavailable (not installed)           |
  | Lake Score           | N/A (no scored questions asked)             |
  | Diagrams produced    | 5 (architecture, data flow, error, deploy,  |
  |                      |    user flow)                               |
  | Stale diagrams found | 0                                           |
  | Unresolved decisions | 3 (TD-A, TD-B, TD-C → final gate)           |
  | Reality rows         | 7/7 rows (PLAN_REALITY), 2 unverified       |
  +====================================================================+
```

<!-- autoplan-baseline-edits:design {"sourceSha256":"65a041b03d9532e928f86c67bb911bebb4dfee19266d1cc2eb386c408c6b3a69","replacements":[{"oldText":"**Phase 0 gate:** no user can log in with the factory password; `git ls-files` shows no `.db`, `.key` or personal file; `.dockerignore` excludes them (verified with `docker build` if Docker is available, else by listing the build context); app restarted twice on the same `MPCP_DATA_DIR` keeps data; backup → change → restore test passes; restore-stage rejects a non-SQLite file, a file over 50 MB and a checksum mismatch; SEC-01 and DB-01 pass. If OD3 confirms HF is production, `/api/health` after an HF Space restart shows the persistent `DATA_DIR` and data intact.\n","newText":"**0.12 Phase 0 user-facing screens** (ship with Phase 0, because every user meets them on deploy day):\n- **Forced password change.** One page with:\n  - the copy \"Your password must be changed before you continue (security update)\";\n  - the password rules shown inline (minimum 10 characters, not the username);\n  - server errors (mismatch, rule failure) rendered next to the field.\n\n  On success it redirects to `/`. Every API call from a flagged user returns JSON 403 `{code:\"password_change_required\"}`, which `apiFetch()` turns into a redirect to `/change_password`.\n- **Login copy.**\n  - Failure: \"Invalid username or password\".\n  - Once locked: \"Too many attempts. Try again in N minutes, or ask an administrator.\"\n  - Unknown usernames get the same messages, so the page does not reveal which usernames exist.\n- **Admin panel locks.** A \"Locked until\" column with a \"Clear lock\" button that asks for confirmation.\n- **One-time release note**, shown after the password change: \"Security update: passwords reset, department must be selected, scores marked provisional.\"\n- **Department picker for master_admin.** Shown as the landing state when no department is selected (the `{code:\"dept_required\"}` 400 opens it). With no departments it points to \"Create department\". The selected department shows as a badge in the header. Switching department reloads all data.\n\n**Phase 0 gate:** no user can log in with the factory password; `git ls-files` shows no `.db`, `.key` or personal file; `.dockerignore` excludes them (verified with `docker build` if Docker is available, else by listing the build context); app restarted twice on the same `MPCP_DATA_DIR` keeps data; backup → change → restore test passes; restore-stage rejects a non-SQLite file, a file over 50 MB and a checksum mismatch; SEC-01 and DB-01 pass; browser check of the deploy-day path (logged out by key rotation → login → forced password change → release note → department picker for master_admin) and of the lockout copy. If OD3 confirms HF is production, `/api/health` after an HF Space restart shows the persistent `DATA_DIR` and data intact.\n"},{"oldText":"- Every rejection names its reason in the UI (locked FY, closed CP, not the owner, duplicate key), never a generic failure.\n\n","newText":"- Every rejection names its reason in the UI (locked FY, closed CP, not the owner, duplicate key), never a generic failure.\n\n**1.14 UI contract for the integrity changes** (checkpoint 1a; reuses the existing `toast()`, modal system, `esc()` and `:root` CSS variables in `index.html`):\n- **Error catalogue.** The server returns `{code, message, details}`. Codes and copy:\n  - `fy_locked`: \"FY <fy> is locked by <user>: <reason>\"\n  - `cp_closed`, `cp_deleted`: \"This CP is closed / deleted\"\n  - `not_owner`: \"You are not an owner of this CP\"\n  - `duplicate_key`, `duplicate_ref`, `duplicate_emp_code`\n  - `date_fy_mismatch`, `date_out_of_range`\n  - `password_change_required`, `dept_required`, `locked_account`\n  - `busy`: \"The system is busy. Your entry was not saved. Retry\"\n  - `forbidden_capability`: \"Requires <role>\"\n  - `server_error`: \"Something went wrong (ref: <request id>)\"\n\n  Placement: errors show inline on forms, in the per-row table for imports, and as a toast only for background actions. A test fails if any server code lacks a UI string.\n- **`apiFetch()` behaviour:**\n  - 401 saves the unsent Quick Entry form to sessionStorage, goes to login, then restores the form.\n  - 403 `password_change_required` redirects to the change-password page.\n  - 400 `dept_required` opens the department picker.\n  - 503 retries once after 1 s, then shows `busy` and keeps the form.\n  - 500 shows `server_error` with a copyable request id.\n  - Every mutating call disables its trigger while in flight.\n- **Lock state shown up front.** FY selectors show a lock icon with \"Locked by X on date: reason\". Quick Entry, import and edit views for a locked FY become read-only before the user types.\n- **Add vs replace in Quick Entry.** Before submit, the form shows \"Current total: N. This entry adds M, giving N+M\". Users with `perf.edit` get a separate \"Correct total (replace)\" action. Its dialog shows old → new and requires a reason. Users without `perf.edit` never see it.\n- **Import results view.** After an import, a summary bar (\"A added, R replaced, S skipped, X rejected\") sits above a per-row table (row number, key, outcome, reason). Rejected rows can be downloaded as CSV.\n- **One destructive-confirm dialog**, used for whole-FY delete, department deactivation and removal, and hard delete:\n  - It states the scope (\"Deletes 1,240 rows for FY 2082-83 in Sales\"), says a backup is taken first, and requires typing the exact FY or department code.\n  - Progress shows \"Taking backup before delete…\".\n  - On failure: \"Backup failed; nothing was deleted.\"\n- **Soft-deleted and closed items.** Reports show them muted, with a \"Deleted <date>\" or \"Closed\" tag. Master lists get a \"Show deleted\" toggle (dept_admin and above), with a **Restore** action that is audited.\n- **Capability-aware actions.** `/api/auth/me` returns the user's capabilities. Delete, Replace, Lock, Transfer and Restore are hidden or disabled with a \"Requires <role>\" tooltip when the user lacks them. The tab editor states that it controls visibility only.\n- **Staff scope in analytics.** For staff, dashboards and charts aggregate only the staff member's own rows (consistent with OD6), never department totals.\n- **Empty states:**\n  - \"No results recorded for you in FY <fy> yet\"\n  - \"Your account is not linked to an employee record; contact your department admin\"\n  - \"No active CPs assigned to you\"\n- **Banner placement (1.12).** Directly above the score figures on Dashboard and every Reports tab (overview, YoY, employee, MPCP, location), in neutral warning styling, not dismissible. Also printed in the header of every CSV and Excel export.\n- **Persistence warning.** master_admin sees a warning banner when `/api/health` reports a sentinel younger than the last restart, meaning the data directory may not be persistent.\n- **FY lock dialog.** Visible only with `fy.lock`. A required reason field; lock history is shown in a details panel.\n- **Backups panel** (master_admin):\n  - lists the kept backups with dates;\n  - \"Back up now\" button;\n  - \"Stage restore\" with file upload, whose rejections use the catalogue;\n  - a persistent \"Restore pending; applies on next restart\" banner once a restore is staged.\n- **Owner data-issue review.** `tools/migrate.py` writes the `migration_report` and duplicate pre-check results as CSV files in `DATA_DIR/reports/`. The owner reviews those files; there is no in-app view in Phase 1.\n\n**1.15 Transfer dialog** (checkpoint 1b). On the employee row (master_admin only):\n1. Pick a target department; only active departments are listed.\n2. Preview: \"Closes N CP assignments; past results stay in <source>\".\n3. Choose an effective date, then confirm.\n\nAfterwards the source row shows \"Transferred to <dept> on <date>\".\n\n"},{"oldText":"- **1a:** 1.2, 1.3, 1.6, 1.7, 1.8, 1.9, 1.11, 1.12, 1.13 (except the restore-stage and transfer items), plus the 1.10 schema change and `log_audit` extension (old/new value, reason, dept_code) that 1.6, 1.8 and 1.9 audit through. In 1a, ownership checks (1.6, 1.9) read the existing `cp_owners` ∪ `emp_cps` tables.\n- **1b:** 1.4 and 1.5, which switch ownership checks to `cp_assignments`, plus the remaining 1.10 audit call sites (MP/CP versions, assignments, transfers).\n","newText":"- **1a:** 1.2, 1.3, 1.6, 1.7, 1.8, 1.9, 1.11, 1.12, 1.13 (except the restore-stage and transfer items), 1.14, plus the 1.10 schema change and `log_audit` extension (old/new value, reason, dept_code) that 1.6, 1.8 and 1.9 audit through. In 1a, ownership checks (1.6, 1.9) read the existing `cp_owners` ∪ `emp_cps` tables.\n- **1b:** 1.4, 1.5 and 1.15, which switch ownership checks to `cp_assignments`, plus the remaining 1.10 audit call sites (MP/CP versions, assignments, transfers).\n"},{"oldText":"- 1.13 tests: a write blocked past busy_timeout returns 503; a forced 500 response body contains no exception text and carries a request id.\n","newText":"- 1.13 tests: a write blocked past busy_timeout returns 503; a forced 500 response body contains no exception text and carries a request id.\n- 1.14 tests: every server error code has a UI string; Restore of a soft-deleted CP works and is audited.\n- **Browser checks** (via `/qa` on a local run), covering:\n  - first login after key rotation through the forced password change;\n  - add, then replace, in Quick Entry, with the totals shown correctly;\n  - an import with mixed outcomes, showing the results table;\n  - a locked-FY entry attempt, where inputs are read-only;\n  - delete a CP, then view a report showing it tagged \"Deleted\";\n  - a staff dashboard showing only own data.\n"}]} -->

### Design review (Phase 2)

**System audit.** UI scope: changes to the existing single page `index.html` (Operate / App UI), plus the server-rendered login, change-password and admin pages in `app.py`. No DESIGN.md exists, so `/design-consultation` is recommended later. Existing tokens are in `index.html` `:root` (`--red #FF2D3A`, `--green #10DF8A`, `--font-head`, `--font-body`, `--font-mono`). Existing components: `toast()`, the modal system, `esc()` at line 867, `pc()`/`pctCol()` RAG colouring, and the header user badge (`renderUserBadge` at line 1593). No prior design reviews exist.

**Step 0.** Initial design completeness 3/10. The plan said what the server rejects, almost never what the user sees. A 10 names every new state, its copy, its placement and its recovery. Focus: all 7 dimensions (autoplan P1).

**Mockups:** skipped (taste decision 21). The changes are message, state and dialog additions inside an established app. A paid image round and a feedback board would stop the pipeline. `/design-review` after implementation covers the visual QA.

**Dual voices.** Claude subagent: completed, INPUT `bf6369ac…` matches the snapshot. Codex: not installed, so outside coverage is unavailable **[single-model]**.

```
DESIGN OUTSIDE VOICES — LITMUS SCORECARD:
  Check                                    Claude        Codex  Consensus
  1. Brand unmistakable in first screen?   N/A (OPERATE) N/A    N/A
  2. One strong visual anchor?             NOT SPEC'D    N/A    N/A
  3. Scannable by headlines only?          NOT SPEC'D    N/A    N/A
  4. Each section has one job?             YES (H1 banner placement fixed) N/A N/A
  5. Cards actually necessary?             N/A (no new cards) N/A N/A
  6. Motion improves hierarchy?            N/A (no motion) N/A   N/A
  7. Premium without decorative shadows?   N/A           N/A    N/A
  Hard rejections triggered:               none          N/A    N/A
```

Classifier: **OPERATE** (app UI). App UI rules apply: utility copy, calm hierarchy, no new cards.

| Pass | Before | After | Decisions (auto, P5 structural) | Remaining |
|---|---|---|---|---|
| 1 Information architecture | 4 | 8 | Banner placed above score figures, non-dismissible, also in export headers (H1); lock state shown before typing (H2); deleted/closed items muted with tags and a Restore action (H3); department badge, plus full reload on switch | Exact visual weight of the banner relies on existing tokens; checked by `/design-review` |
| 2 Interaction states | 2 | 8 | Error catalogue with copy (SP1); `apiFetch()` 401/403/400/503/500 behaviour (S1, S3, S5, S7); import summary and per-row table (S6); in-flight disable for every mutating call (S8); empty-state copy (S4) | Loading copy for long imports is generic ("Importing…") |
| 3 Journey | 2 | 8 | Deploy-day path with release note and browser check (J1); add-vs-replace preview in Quick Entry (J2); one destructive-confirm dialog (J3); transfer dialog 1.15 (J4); owner reviews data issues as CSV (J5) | Staging walk-through depends on OD3 |
| 4 AI slop risk | 6 | 8 | Specific copy written for every state; no new cards, gradients or decoration; reuse of existing tokens | none |
| 5 Design system | 3 | 7 | Reuse of `:root` variables, `toast()`, the modal system and `esc()` stated in 1.14 | No DESIGN.md; `/design-consultation` deferred (taste decision 26) |
| 6 Responsive and a11y | 2 | 6 | Dialogs reuse the existing modal (keyboard Esc and focus as today) | Keyboard focus order for the new dialogs, `aria-live` for the error region, 44 px targets: deferred to the existing-app accessibility pass (taste decision 27) |
| 7 Unresolved decisions | — | — | 7 implementer ambiguities resolved (error placement, undelete, accumulated totals, department context, staff analytics scope, banner tabs, persistence warning) | 0 |

**Overall design score:** 2/10 → 6/10, the lowest pass score after fixes (Pass 6). Pass 6 stays below 8 because accessibility for the whole existing app was never specified. Fixing only the new dialogs would be inconsistent, so it is deferred as one item, not patched piecemeal.

**NOT in scope (design):** DESIGN.md creation; a full accessibility pass of the existing app; mockups; an in-app data-issues viewer (CSV for now); mobile layout redesign (existing 900 px breakpoint kept).

**What already exists:** `toast()`, the modal system, `esc()`, `:root` tokens, the RAG colour helpers, `renderUserBadge` and Tom Select dropdowns. All are reused.

<!-- autoplan-accepted:design -->
- Step 0.12 ships with Phase 0. It covers the forced password change page (copy, inline rules, inline errors, redirect to `/`), JSON 403 `password_change_required` handled by `apiFetch()`, generic login failure and lockout copy that does not reveal usernames, the admin "Locked until" column with a confirmed "Clear lock", the one-time release note, and the master_admin department picker landing state with a header badge and full reload on switch. Verify: the Phase 0 gate browser check of the deploy-day path and of the lockout copy.
- Step 1.14, checkpoint 1a, covers:
  - the error catalogue with copy and placement rules;
  - `apiFetch()` handling for 401 (with Quick Entry draft restore), 403, 400, 503 retry and 500 with request id, plus in-flight disable for all mutating calls;
  - read-only lock state shown up front;
  - the add-vs-replace preview, with a separate audited replace dialog only for `perf.edit` holders;
  - the import summary and per-row table with a rejected-rows CSV;
  - one destructive-confirm dialog with scope, typed code, backup progress and failure copy;
  - muted deleted/closed items with a "Show deleted" toggle and an audited Restore;
  - capability-aware actions from `/api/auth/me`, staff analytics limited to own rows, and the empty-state copy;
  - banner placement above scores on Dashboard and every Reports tab and in export headers;
  - the master_admin persistence warning, the FY lock dialog with required reason, and the Backups panel with restore-pending banner;
  - owner data-issue review via CSV files in `DATA_DIR/reports/`.

  Verify: the error-code UI-string test, the Restore test, and the 1a gate browser checks (first login, add then replace, mixed import, locked FY, deleted CP in a report, staff dashboard).
- Step 1.15 transfer dialog in checkpoint 1b: active target departments only, a preview of closed assignments, an effective date, and a "Transferred to" marker afterwards. Verify: transfer test plus a manual browser check.
<!-- /autoplan-accepted:design -->

<!-- autoplan-baseline-edits:dx {"sourceSha256":"3bd61d3a75052d9bf53f2ea5a878d601dfebcdb83732acb95484c49b8bf7f172","replacements":[{"oldText":"**0.9 Backup and restore (acceptance).** `tools/backup.py` (online backup of `master.db` and every department DB, checksum manifest, keep 30) and `tools/restore.py` (verifies checksums, saves a pre-restore copy, restores). Restore requires the app to be stopped. The app writes its process id to `DATA_DIR/.app.pid` at start and removes it at exit. `restore.py` refuses while that file names a live process. A master-admin-only `POST /api/admin/backup` triggers the same code. Test: back up, change data, restore, compare row counts and checksums.\n","newText":"**0.9 Backup and restore (acceptance).** `tools/backup.py` (online backup of `master.db` and every department DB, checksum manifest, keep 30) and `tools/restore.py` (verifies checksums, saves a pre-restore copy, restores). Restore requires the app to be stopped. The app holds an exclusive SQLite lock on `DATA_DIR/.app.lock.db` for its lifetime (stdlib only, the same on Windows and Linux, released automatically if the process dies). `restore.py` tries that lock with no wait; if it is held, it exits 1 with `app_running` and the fix \"stop the app, then re-run\". CLI: `restore.py --list` and `restore.py <backup-id> [--dry-run] [--yes]`. A master-admin-only `POST /api/admin/backup` triggers the same code. Test: back up, change data, restore, compare row counts and checksums.\n"},{"oldText":"**Restore on HF**, where the app cannot be stopped from outside: a master_admin uploads or selects a backup through `POST /api/admin/restore-stage`, which verifies checksums and writes it to `DATA_DIR/restore-pending/`. On the next start, before the app serves requests, it detects that folder, saves a pre-restore copy, restores and removes the folder. The steps are written into `MPCP_DEPLOYMENT_GUIDE.md`.\n","newText":"**Restore on HF**, where the app cannot be stopped from outside: a master_admin uploads or selects a backup through `POST /api/admin/restore-stage`, which verifies checksums and writes it to `DATA_DIR/restore-pending/`. On the next start, before the app serves requests, it detects that folder and saves a pre-restore copy. It then restores into temporary files and renames each DB into place atomically, and removes the folder. On any failure, the pre-restore copies stay live and the folder moves to `restore-failed-<ts>/` with an `error.txt`. `/api/health` and the Backups panel then show `restore_failed` with the reason. A failed restore is never retried silently on the next boot. The steps are written into `MPCP_DEPLOYMENT_GUIDE.md`.\n"},{"oldText":"**Phase 0 gate:** no user can log in with the factory password; `git ls-files` shows no `.db`, `.key` or personal file; `.dockerignore` excludes them (verified with `docker build` if Docker is available, else by listing the build context); app restarted twice on the same `MPCP_DATA_DIR` keeps data; backup → change → restore test passes; restore-stage rejects a non-SQLite file, a file over 50 MB and a checksum mismatch; SEC-01 and DB-01 pass; browser check of the deploy-day path (logged out by key rotation → login → forced password change → release note → department picker for master_admin) and of the lockout copy. If OD3 confirms HF is production, `/api/health` after an HF Space restart shows the persistent `DATA_DIR` and data intact.\n","newText":"**0.13 Developer and operator contract** (Phase 0):\n- **README quickstart**, copy-paste and tested at the Phase 0 gate on a fresh clone:\n  1. `pip install -r requirements.txt -r requirements-dev.txt`\n  2. `python tools/create_admin.py --username admin --password-stdin`\n  3. `python tools/seed_demo.py` (the two synthetic test departments)\n  4. `python app.py`\n  5. `pytest`\n\n  Target: a logged-in local app with demo data in under 5 minutes.\n- **`tools/create_admin.py`**: non-interactive, reads the password from stdin, and sets `must_change_password=1`. With no admin, startup prints that exact command and exits 1 (`no_admin`). `MPCP_ALLOW_NO_ADMIN=1` overrides this.\n- **`tools/seed_demo.py --data-dir <dir>`** reuses the test fixtures. It refuses to run against a `DATA_DIR` that already holds data.\n- **Shared CLI contract** for every `tools/*.py` script (backup, restore, migrate, unlock_user, create_admin, seed_demo), built on one argparse base:\n  - `--data-dir` (default from `config.py`), `--help` and `--json`;\n  - exit 0 on success, 1 on operational failure, 2 on usage error; errors go to stderr;\n  - destructive actions need `--yes` and never prompt when stdin is not a TTY, failing fast with exit 2 and naming the flag.\n- **Configuration.** `config.py` reads every setting from the environment, and the README lists them in one table (name, default, local value, HF value, effect), with a `.env.example`:\n  - `MPCP_DATA_DIR`, `MPCP_SECRET_KEY` (falls back to `SECRET_KEY`), `MPCP_SECURE_COOKIES`, `MPCP_SESSION_HOURS`, `MPCP_ADMIN_INITIAL_PASSWORD`;\n  - `MPCP_TRUSTED_PROXIES`: the number of trusted proxy hops, 0 locally and 1 on HF;\n  - `MPCP_LOGIN_MAX_ATTEMPTS` (5), `MPCP_LOGIN_LOCK_MINUTES` (15), `MPCP_BUSY_TIMEOUT_MS` (5000), `MPCP_BACKUP_KEEP` (30), `MPCP_RESTORE_MAX_MB` (50), `MPCP_AUTO_MIGRATE` (1).\n- **Startup failures** print a code, the context, the exact fix command and a log path, then exit 1:\n  - `config_missing_data_dir` names `MPCP_DATA_DIR=/data`;\n  - `migration_failed` names the migration id, DB path, SQL error, the DBs already migrated, the pre-migration backup id and `DATA_DIR/logs/migrate-<ts>.log`;\n  - `duplicates_found` names `DATA_DIR/reports/duplicates-<db>.csv` and the fix \"resolve per OD11, then run `migrate.py --dry-run`\";\n  - `backup_failed` names the path and free disk space, and nothing is migrated.\n- **Docs:**\n  - `docs/errors.md` has one heading per error code, and the code-catalogue test checks each code has an entry;\n  - `MPCP_DEPLOYMENT_GUIDE.md` has a runbook with exact commands (backup, restore local and HF-staged, dry-run migration, unlock user, create admin, HF cutover, where to read HF Space logs);\n  - the CSV report columns and the role → capability matrix are documented;\n  - `MPCP_TEST_RESULTS.md` is generated from `pytest --junitxml` plus the browser-check checklist.\n\n**Phase 0 gate:** no user can log in with the factory password; `git ls-files` shows no `.db`, `.key` or personal file; `.dockerignore` excludes them (verified with `docker build` if Docker is available, else by listing the build context); app restarted twice on the same `MPCP_DATA_DIR` keeps data; backup → change → restore test passes; restore-stage rejects a non-SQLite file, a file over 50 MB and a checksum mismatch; SEC-01 and DB-01 pass; the README quickstart runs on a fresh clone in under 5 minutes on Windows and Linux; every tool returns the documented exit codes and never blocks with stdin closed; browser check of the deploy-day path (logged out by key rotation → login → forced password change → release note → department picker for master_admin) and of the lockout copy. If OD3 confirms HF is production, `/api/health` after an HF Space restart shows the persistent `DATA_DIR` and data intact.\n"},{"oldText":"**1.1 Migration runner (D13).** `database/migrations/` with numbered Python migrations and a `schema_migrations` table in every DB. *(Built in Phase 0 step 0.5b.)* The runner runs at startup on `master.db` and every department DB, and on department creation. It takes a backup (0.9) first, **only when at least one migration is pending**, so restarts do not rotate out manual backups. It holds an exclusive file lock (`DATA_DIR/.migrate.lock`) so two processes cannot migrate at once. The app is documented as single-worker until the WSGI change (N8). The runner asserts each DB is not in WAL mode (the default rollback journal is kept), which the cross-file transaction in 1.5 relies on. Each migration runs in one transaction per DB; on error that DB rolls back and startup stops with a clear message. Migration 0001 is the current full schema, including everything in the never-called `init_db()` plus `entry_date` and `status`, so `salesmarketing.db` and new departments become current. `init_db()` and the ad-hoc `_ensure_mpcp_status_columns` are retired. `tools/migrate.py --dry-run <copy-dir>` runs every pending migration against copies of the databases and reports per-DB changes and duplicate pre-check results without touching the originals.\n","newText":"**1.1 Migration runner (D13).** `database/migrations/` with numbered Python migrations and a `schema_migrations` table in every DB. *(Built in Phase 0 step 0.5b.)* The runner runs at startup on `master.db` and every department DB, and on department creation. It takes a backup (0.9) first, **only when at least one migration is pending**, so restarts do not rotate out manual backups. It holds an exclusive SQLite lock on `DATA_DIR/.migrate.lock.db`, so two processes cannot migrate at once. Acquisition waits at most 30 s, then exits 1 with `migrate_lock_held` and the fix \"stop the other process\". The lock is released automatically if its holder dies, so stale locks cannot exist. With `MPCP_AUTO_MIGRATE=0`, startup refuses while migrations are pending, lists them and names `migrate.py --apply`. There are no down-migrations; rollback means restoring the pre-migration backup. The app is documented as single-worker until the WSGI change (N8). The runner asserts each DB is not in WAL mode (the default rollback journal is kept), which the cross-file transaction in 1.5 relies on. Each migration runs in one transaction per DB; on error that DB rolls back and startup stops with a clear message. Migration 0001 is the current full schema, including everything in the never-called `init_db()` plus `entry_date` and `status`, so `salesmarketing.db` and new departments become current. `init_db()` and the ad-hoc `_ensure_mpcp_status_columns` are retired. `tools/migrate.py --dry-run <copy-dir>` runs every pending migration against copies of the databases and reports per-DB changes and duplicate pre-check results without touching the originals.\n"},{"oldText":"- **Login:** 5 failed attempts per username lock it for 15 minutes (OD9). Counters live in `users.failed_logins` / `users.locked_until`. Attempts on unknown usernames go to the `login_attempts` table, keyed by client IP, with the same threshold. Client IP comes from Werkzeug `ProxyFix` with exactly one trusted hop (the HF proxy), set by `MPCP_TRUSTED_PROXIES` (default 0 for local runs). Locks always expire after 15 minutes, so no one can permanently lock out `admin`. A master_admin can clear any lock from the admin panel, and `tools/unlock_user.py <username>` clears one from the server shell. Each attempt is audited.\n","newText":"- **Login:** 5 failed attempts per username lock it for 15 minutes (OD9). Counters live in `users.failed_logins` / `users.locked_until`. Attempts on unknown usernames go to the `login_attempts` table, keyed by client IP, with the same threshold. The per-IP limit applies to known usernames too, so the visible behaviour cannot reveal which usernames exist. Client IP comes from Werkzeug `ProxyFix` with exactly one trusted hop (the HF proxy), set by `MPCP_TRUSTED_PROXIES` (default 0 for local runs). Locks always expire after 15 minutes, so no one can permanently lock out `admin`. A master_admin can clear any lock from the admin panel, and `tools/unlock_user.py <username>` clears one from the server shell. Each attempt is audited.\n"},{"oldText":"**1.9 Race-free submission write (D5, part of D9, part of D1).** `services/submission_service.write_result()` validates employee, CP (exists, active, not deleted), assignment (submitter owns the CP, or holds `perf.submit.any`) and FY lock. It then writes inside `BEGIN IMMEDIATE` with `INSERT … ON CONFLICT(emp_id, cp_id, period_key) DO UPDATE`. Mode `add` keeps today's intended \"accumulate daily entries into the month\" behaviour, now atomic. Mode `replace` is a correction. It applies when `overwrite` is sent, needs `perf.edit` and is audited with old and new values. `overwrite` without `perf.edit` is rejected with HTTP 403 and nothing is written; it never falls back to add mode. Explicit status overrides (C, NC, NA) are stored as given, with NA stored as NA. The C/NC formula itself is unchanged until Phase 2.\n","newText":"**1.9 Race-free submission write (D5, part of D9, part of D1).** `services/submission_service.write_result()` validates employee, CP (exists, active, not deleted), assignment (submitter owns the CP, or holds `perf.submit.any`) and FY lock. It then writes inside `BEGIN IMMEDIATE` with `INSERT … ON CONFLICT(emp_id, cp_id, period_key) DO UPDATE`. Mode `add` keeps today's intended \"accumulate daily entries into the month\" behaviour, now atomic. Mode `replace` is a correction. It applies when `overwrite` is sent, needs `perf.edit` and is audited with old and new values. `overwrite` without `perf.edit` is rejected with HTTP 403 and nothing is written; it never falls back to add mode. Explicit status overrides (C, NC, NA) are stored as given, with NA stored as NA. The C/NC formula itself is unchanged until Phase 2. Every mutating submission carries an `Idempotency-Key` (a UUID per form submission, generated by `apiFetch()`). `write_result()` records keys for 24 hours and returns the original result on replay, so a retry, a lost response or a resubmit never adds twice. Only `busy`, raised before the write starts, is retried automatically.\n"},{"oldText":"**1.10 Audit service (D22).** `log_audit` gains `dept_code`, `entity`, `old_value`, `new_value` and `reason`. It is called for MP/CP create, edit and delete, assignment changes, every performance write and correction, FY lock and unlock, user and permission changes, imports (per row outcome summary) and transfers. Failures are logged to stderr instead of being silently dropped. There is no route that edits or deletes audit rows, and none is added.\n","newText":"**1.10 Audit service (D22).** `log_audit` gains `dept_code`, `entity`, `old_value`, `new_value` and `reason`. It is called for MP/CP create, edit and delete, assignment changes, every performance write and correction, FY lock and unlock, user and permission changes, imports (per row outcome summary) and transfers. For destructive and replace writes (perf row and bulk delete, replace mode, whole-FY delete, hard delete, Restore, transfer), the audit row is written through `log_audit(conn=…)` on the same connection with `master.db` attached, inside the same transaction. If the audit write fails, the whole change rolls back and the request returns 500 `audit_failed`. For non-destructive writes, an audit failure is logged to stderr with the request id. There is no route that edits or deletes audit rows, and none is added.\n"},{"oldText":"- **Error catalogue.** The server returns `{code, message, details}`. Codes and copy:\n","newText":"- **Error format.** Errors are RFC 9457 `application/problem+json`: `type` (a link to the code's anchor in `docs/errors.md`), `title`, `status`, `detail`, `instance` (the request id), plus `code` and `details` as extension members. Messages name the actual values:\n  - duplicates name the conflicting value and the existing row (\"CP ref MGR-CP-1.1.2 already exists; edit it, or Restore it if deleted\");\n  - date errors echo both the date-derived and the submitted FY/month, and give the supported BS range;\n  - capability errors name the capability and the role, and who can grant it (\"Requires perf.edit (dept_admin); ask your department admin\");\n  - `dept_required` names `POST /api/auth/switch_dept`.\n\n  Typed confirmations are enforced by the server (`confirm=<FY or dept code>` in the body), not only by the UI. The Backups panel offers no download: backup files contain password hashes and stay on the server.\n- **Error catalogue.** Codes and copy:\n"},{"oldText":"- 1.14 tests: every server error code has a UI string; Restore of a soft-deleted CP works and is audited.\n","newText":"- 1.14 tests: every server error code has a UI string and a `docs/errors.md` entry; Restore of a soft-deleted CP works and is audited.\n- DX tests:\n  - replaying the same `Idempotency-Key` adds once;\n  - a forced audit failure on a perf delete rolls back the delete and returns `audit_failed`;\n  - the migrate lock times out with `migrate_lock_held`;\n  - a failed staged restore leaves the old data live and creates `restore-failed-<ts>/`;\n  - a server-side confirm mismatch is rejected.\n"}]} -->

### DX review (Phase 2.5) — mode DX POLISH (autoplan override)

**Product type:** an internal web application. The developer-facing surface is the owner-developer, plus the AI coding agent who implements and maintains it: local setup, tests, `tools/*.py`, startup errors, the JSON API error contract and the upgrade path. Classified as Platform + CLI (auto-decided, P6).

```
TARGET DEVELOPER PERSONA
========================
Who:       The owner-developer (Windows, VS Code, Claude Code), and the AI agent working for them
Context:   Implements Phase 0/1, runs it locally, deploys to the HF Space, recovers from failures
Tolerance: About 5 minutes to a running local app; an agent cannot answer prompts and reads errors literally
Expects:   One README path, non-interactive tools, errors that name the fix
```

**Empathy narrative (from the plan as written before DX fixes).** I clone the branch on my Windows laptop and look for a README quickstart. There isn't one. I install requirements and run `python app.py`. Startup says no admin exists and tells me to create one, without naming the command. I find `MPCP_ADMIN_INITIAL_PASSWORD` by reading `config.py`, restart and log in. The forced password change comes next, then an empty department picker. I create a department, an employee and a CP by hand before I can try Quick Entry. Twenty-plus minutes in, I run `restore.py` to practise a restore. It waits on a prompt my agent cannot answer, and the PID-file check behaves differently on Windows.

**Competitive benchmark** (reference knowledge; no fresh measurement):

| Tool | Start → result | Time + evidence type | DX choice |
|---|---|---|---|
| Typical Flask app with seed command | clone → logged-in demo | 2–5 min, reported norm (estimate) | `flask seed`, README quickstart |
| Django admin quickstart | clone → admin login | ~3 min, reported norm (estimate) | `createsuperuser` command |
| MPCP before DX fixes | clone → Quick Entry on demo data | 20–30 min, estimated | manual setup |
| MPCP after DX fixes | clone → logged-in demo with data | under 5 min, target, measured at the Phase 0 gate | `create_admin.py` + `seed_demo.py` |

**TTHW target:** Competitive (2–5 min), auto-decided P5. **Magical moment:** within one session, the quickstart reaches a seeded dashboard and `pytest` runs green. Delivered by existing capability (test fixtures reused as `seed_demo.py`). No new service.

**Developer journey map**

```
STAGE        | DEVELOPER DOES                         | FRICTION (before)                    | STATUS
1 Discover   | opens README                           | no quickstart                        | fixed (0.13)
2 Install    | pip install requirements(+dev)         | unpinned deps                        | fixed (0.7)
3 Hello world| create_admin, seed_demo, run, login    | unnamed admin bootstrap, no data     | fixed (0.13)
4 Real usage | Quick Entry, imports, tools            | double-add on retry, prompts         | fixed (Idempotency-Key, --yes)
5 Debug      | reads startup or API errors            | "clear message" undefined            | fixed (codes, logs, problem+json, docs/errors.md)
6 Upgrade    | pulls new version, restarts            | auto-migrate with no opt-out         | fixed (MPCP_AUTO_MIGRATE, runbook)
```

**First-time developer report (before fixes):**
- T+0:00 no README quickstart.
- T+2:00 startup says "no admin" without the command.
- T+6:00 finds the env var in `config.py`.
- T+9:00 empty department picker.
- T+20:00 first Quick Entry.
- T+25:00 `restore.py` hangs on a prompt under the agent.

All items are addressed by 0.13, 1.1, 1.9 and 1.14.

**Dual voices:** Claude subagent completed, INPUT `70bf1589…` matches. Codex not installed, so the outside voice is unavailable **[single-model]**.

```
DX DUAL VOICES — CONSENSUS TABLE:
  Dimension                           Claude  Codex  Consensus
  1. Getting started < 5 min?          No→fixed N/A   N/A
  2. API/CLI naming guessable?         Partly   N/A   N/A
  3. Error messages actionable?        No (3 CAP4) N/A N/A
  4. Docs findable & complete?         No→fixed N/A   N/A
  5. Upgrade path safe?                Partly   N/A   N/A
  6. Dev environment friction-free?    No (Windows locks) N/A N/A
Single-voice critical findings: 3 CAP4 items, all fixed in the plan.
```

**Error path matrix (agent-ready-v1, after fixes)**

```
Path                         | Class      | what | fix | recovery | code | context | trace | redaction | channel | Cap
startup no MPCP_DATA_DIR     | usage      | pass | pass| N/A      | pass | pass    | N/A   | pass      | pass    | —
migration failure            | unexpected | pass | pass| pass     | pass | pass    | pass  | pass      | pass    | —
perf delete + audit failure  | unexpected | pass | pass| pass     | pass | pass    | pass  | pass      | pass    | — (was CAP4)
restore.py with app running  | usage      | pass | pass| pass     | pass | pass    | N/A   | pass      | pass    | — (was CAP4)
add-mode retry after timeout | conflict   | pass | pass| pass     | pass | pass    | N/A   | pass      | pass    | — (was CAP6)
```

**DX scorecard** (pass scores before → after fixes)

```
| Dimension            | Score  | Prior  | Trend  |
| Getting Started      | 3 → 8  | —      | first  |
| API/CLI/SDK          | 6 → 8  | —      | first  |
| Error Messages       | 4 → 8  | —      | first  |
| Documentation        | 4 → 8  | —      | first  |
| Upgrade Path         | 5 → 7  | —      | first  |
| Dev Environment      | 4 → 7  | —      | first  |
| Community            | 5 → 5  | —      | first  | (internal tool; a contributing guide is N/A for a single owner)
| DX Measurement       | 3 → 6  | —      | first  |
| TTHW                 | 20–30 min → <5 min target |
| Competitive Rank     | Red Flag → Competitive (target) |
| Magical Moment       | designed via seed_demo + quickstart |
| Mode                 | POLISH |
| Overall DX           | 3 → 5 (lowest pass) |
```

Upgrade Path stays at 7: there are no down-migrations (restore instead), which is accepted as opinionated. Dev Environment stays at 7: no CI workflow runs the tests on Windows and Linux (deferred, taste decision 33). DX Measurement stays at 6: TTHW is measured once at the Phase 0 gate, not tracked continuously.

**DX implementation checklist:** TTHW under 5 min ✓ planned; one-command install ✓; first run shows a seeded dashboard ✓; every error meets the agent-ready contract ✓ planned; names guessable ✓; sensible defaults ✓; copy-paste docs ✓; upgrade runbook ✓; CI ✗ (deferred); changelog ✓ (`MPCP_CHANGELOG.md`).

**NOT in scope (DX):** CI workflow (deferred); a single `python -m mpcp` entry point (separate scripts with a shared base are enough); down-migrations; backup download.

**What already exists:** test fixtures (reused for `seed_demo`), `config.py` (planned), the error catalogue (1.14), the deployment guide (required document).

<!-- autoplan-accepted:dx -->
- Step 0.13 (Phase 0) covers:
  - a README quickstart, tested on a fresh clone on Windows and Linux in under 5 minutes;
  - `tools/create_admin.py` (non-interactive, `--password-stdin`, flags `must_change_password`), with startup exiting `no_admin` and naming that command unless `MPCP_ALLOW_NO_ADMIN=1`;
  - `tools/seed_demo.py`, which reuses the test fixtures and refuses a non-empty `DATA_DIR`;
  - a shared CLI contract for every tool: `--data-dir`, `--help`, `--json`, exit codes 0/1/2, stderr, and `--yes` with no prompt when stdin is not a TTY;
  - the env-var table and `.env.example`, with `MPCP_SECRET_KEY` (falling back to `SECRET_KEY`) and env overrides for login attempts, lock minutes, busy timeout, backup retention, restore size and auto-migrate;
  - coded startup failures with context, fix command and log path: `config_missing_data_dir`, `migration_failed`, `duplicates_found`, `backup_failed`;
  - `docs/errors.md`, the runbook, the CSV schema doc, the capability matrix doc, and `MPCP_TEST_RESULTS.md` generated from junitxml.

  Verify: the Phase 0 gate quickstart and tool exit-code checks.
- Step 0.9:
  - App liveness and the migration lock use SQLite exclusive locks on `.app.lock.db` and `.migrate.lock.db`. These are cross-platform and auto-release, and they supersede the `.app.pid` check recorded in the CEO block.
  - `restore.py --list` and `restore.py <backup-id> [--dry-run] [--yes]`.
  - An HF staged restore is atomic per DB. On failure, the old data stays live, the folder becomes `restore-failed-<ts>/`, and the failure is reported, never silently retried.

  Verify: the restore-failure test.
- Step 1.1: the migrate lock waits at most 30 s and then reports `migrate_lock_held`. `MPCP_AUTO_MIGRATE=0` refuses startup while migrations are pending and names `migrate.py --apply`. Rollback means restoring the pre-migration backup. Verify: the lock-timeout test.
- Step 1.9: an `Idempotency-Key` on every mutating submission, keys kept 24 hours, the original result returned on replay, and only `busy` raised before the write is auto-retried. Verify: the replay test.
- Step 1.10: destructive and replace writes write their audit row in the same transaction via `log_audit(conn=…)` with `master.db` attached. An audit failure rolls back and returns 500 `audit_failed`. Verify: the forced-audit-failure test.
- Step 1.6: the per-IP login limit also applies to known usernames. Verify: the login enumeration test.
- Step 1.14:
  - RFC 9457 problem+json, with a `type` anchor into `docs/errors.md` and `instance` set to the request id;
  - messages that name the values (duplicates, date mismatch, capability and granting role, `dept_required` endpoint);
  - typed confirmations enforced by the server;
  - no backup download.

  Verify: the code-catalogue doc test and the server confirm-mismatch test.
<!-- /autoplan-accepted:dx -->

<!-- autoplan-baseline-edits:eng {"sourceSha256":"88e058b945e530493862694a6db64faaf29ea0e81f81f9e2501101eb2306fef8","replacements":[{"oldText":"### Phase 0 — Secure (4–6 days; includes the migration runner core and porting 48 regression tests)\n","newText":"### Phase 0 — Secure (6–8 days; includes the migration runner core, the named-column INSERT conversion (0.5c) and porting 48 regression tests)\n"},{"oldText":"3. Merge `origin/main`. Resolve `index.html` in favour of the local version, only after a per-hunk check proves every remote hunk is already present locally. The check: `git diff 70d212a origin/main -- index.html > remote.patch`, then `git apply --reverse --check remote.patch` against the local file. It succeeds only if every remote hunk is present. If any hunk is missing, stop and show it to the owner; do not merge.\n","newText":"3. Run `git diff --stat 70d212a origin/main` to list every file the remote commits changed (today only `index.html`). Merge `origin/main`. Resolve `index.html` in favour of the local version, only after a per-hunk check proves every remote hunk is already present locally. The check: `git diff 70d212a origin/main -- index.html > remote.patch`, then `git apply --reverse --check remote.patch` against the local file. It succeeds only if every remote hunk is present. If any hunk is missing, stop and show it to the owner; do not merge. The check can also fail falsely when a local edit touched a hunk's context lines. Stopping in that case is safe, and the owner reviews it by hand.\n"},{"oldText":"- `data/admin.db` and `data/scm.db`, which exist only in git `HEAD` (deleted on disk), via `git show HEAD:data/<name>`.\n- The two DB files inside `stash@{0}`, via `git show stash@{0}:data/<name>`.\n","newText":"- `data/admin.db` and `data/scm.db`, which exist only in git `HEAD` (deleted on disk), via `git cat-file blob HEAD:data/<name>`.\n- The two DB files inside `stash@{0}`, via `git cat-file blob stash@{0}:data/<name>`.\n\nRun the extraction from Git Bash with binary-safe redirection, never PowerShell 5.1, whose `>` re-encodes output and would corrupt the only copies. Each extracted file's SHA-256 must equal the SHA-256 of the `git cat-file` output.\n"},{"oldText":"**0.4 History purge (owner decision OD2).** If approved, run `git filter-repo` on a **fresh mirror clone**, not this working repo, to remove `data/`, `secret.key` and personal files from all history, then force-push `main` from the mirror. The HuggingFace Space repository has its own git history containing the same files, so it is purged the same way or the Space is recreated (also OD2). The local `stash@{0}` content was already exported in 0.2. Afterwards the working repo is re-cloned. Then `fix/phase-0-1` is rebased onto the purged `main` with `git rebase --onto`, and the old stash is dropped only after its export is verified. This is destructive and outward-facing. It is only done after explicit approval and after the owner confirms no other clones need preserving. If not approved, the key rotation in 0.5 still makes the leaked key useless.\n","newText":"**0.4 History purge (owner decision OD2).** If approved, run `git filter-repo` on a **fresh mirror clone**, not this working repo, to remove `data/`, `secret.key` and personal files from all history, then force-push `main` from the mirror. The HuggingFace Space repository has its own git history containing the same files, so it is purged the same way or the Space is recreated (also OD2). The local `stash@{0}` content was already exported in 0.2. Order: the purge runs right after 0.2 (backup) and before 0.3. The working repo is then re-cloned, `fix/phase-0-1` is recreated from the purged `main`, and the 0.1 snapshot is re-applied, followed by 0.3 on the new base. No rebase of an untrack commit is needed. The old stash is dropped only after its export is verified. This is destructive and outward-facing. It is only done after explicit approval and after the owner confirms no other clones need preserving. If not approved, the key rotation in 0.5 still makes the leaked key useless.\n"},{"oldText":"- **Persistence check:** at first initialisation the app writes `DATA_DIR/.persist-sentinel` with a random id and timestamp. `/api/health` reports the sentinel's age, so a restart that shows a fresh sentinel proves the directory is not persistent.\n","newText":"- **Persistence check:** at first initialisation the app writes `DATA_DIR/.persist-sentinel` with a random id and timestamp. `/api/health` returns `persistent: true|false|unknown`. The value is false when the sentinel was created after the current process started while the DBs already contained data. It also echoes `remote_addr` and the `X-Forwarded-For` chain, so the real HF proxy depth for `MPCP_TRUSTED_PROXIES` is measured, not assumed.\n"},{"oldText":"- Cookies: `HttpOnly`, `SameSite=Lax`, `Secure` when `MPCP_SECURE_COOKIES=1`; lifetime from `MPCP_SESSION_HOURS` (default 12, OD9).\n","newText":"- Cookies: `HttpOnly`; `SameSite` from `MPCP_COOKIE_SAMESITE`; `Secure` when `MPCP_SECURE_COOKIES=1`; lifetime from `MPCP_SESSION_HOURS` (default 12, OD9).\n  - Locally the default is `Lax`.\n  - On HF the Space runs inside a cross-site iframe on `huggingface.co`, where Lax cookies are not sent and login would loop. HF therefore uses `SameSite=None; Secure` (OD3, recommended).\n  - Because cross-site cookies are then sent, CSRF protection for **every** mutating request (JSON and forms) is a synchronizer token: the server issues it per session, `apiFetch()` sends it as `X-CSRF-Token`, and the server rejects a missing or wrong token with 403 `csrf_failed`. The `X-Requested-With` header stays as defence in depth.\n"},{"oldText":"Each migration declares `target = master` or `target = department`. `schema_migrations` is tracked separately in each DB file, so master and department migrations share one numbering without conflict. Phase 1 adds later migrations to the same runner.\n","newText":"Each migration declares `target = master` or `target = department`. `schema_migrations` is tracked separately in each DB file, so master and department migrations share one numbering without conflict. Phase 1 adds later migrations to the same runner.\n\n**0.5c SQLite correctness** (Phase 0, before any migration adds a column):\n- **Named-column INSERTs everywhere.** Every positional `INSERT … VALUES(?,…)` is converted to a named-column INSERT. app.py has about 30 such sites, among them `users` (223, 4049, 4859), `perf_cache` (491, 499, 1261), `employees` (522, 703, 904), `perf` (663), `departments` (3983) and `cascade_links` (1205, 1677, 2698, 2826). Index-based row reads (`row[n]`) on altered tables are converted to name access. A test fails on any `INSERT … INTO <table> VALUES` without a column list.\n- **Explicit transactions in the runner.** Connections open with `isolation_level=None`. Each migration runs as an explicit `BEGIN IMMEDIATE` … `COMMIT`, statement by statement. `executescript()` is never used inside a migration, because it commits implicitly. `PRAGMA` and `ATTACH` statements run before `BEGIN`. A test injects a failure into a migration's second statement and asserts the DB checksum and `schema_migrations` are unchanged.\n- **Schema identity by name.** After 0001, the runner compares each DB's tables and column sets by name against the canonical schema, ignoring column order (legacy `_migrate` ALTERs left order differing between files). `migrate.py --dry-run` prints the per-DB diff, and the gate requires an empty diff.\n- **One `get_master_conn`.** The duplicate definition (app.py:60 and 3952) is removed.\n- **Threading model, stated.** `app.run` serves requests on threads inside the single process. Every request opens its own connections, and no connection object is shared or cached across threads. The app-lifetime lock connection (0.9) is opened once at startup and never used by request handlers. CONC-01 and the idempotency tests use real threads with separate connections against a running server, not the single-threaded test client.\n"},{"oldText":"**0.9 Backup and restore (acceptance).** `tools/backup.py` (online backup of `master.db` and every department DB, checksum manifest, keep 30) and `tools/restore.py` (verifies checksums, saves a pre-restore copy, restores). Restore requires the app to be stopped. The app holds an exclusive SQLite lock on `DATA_DIR/.app.lock.db` for its lifetime (stdlib only, the same on Windows and Linux, released automatically if the process dies). `restore.py` tries that lock with no wait; if it is held, it exits 1 with `app_running` and the fix \"stop the app, then re-run\". CLI: `restore.py --list` and `restore.py <backup-id> [--dry-run] [--yes]`. A master-admin-only `POST /api/admin/backup` triggers the same code. Test: back up, change data, restore, compare row counts and checksums.\n","newText":"**0.9 Backup and restore (acceptance).** `tools/backup.py` (online backup of `master.db` and every department DB, checksum manifest, keep 30 routine backups; pre-migration and pre-restore backups are pinned and do not count towards the 30) and `tools/restore.py` (verifies checksums, saves a pre-restore copy, restores). Restore requires the app to be stopped. The app holds an exclusive SQLite lock on `DATA_DIR/.app.lock.db` for its lifetime (stdlib only, the same on Windows and Linux, released automatically if the process dies). `restore.py` tries that lock with no wait; if it is held, it exits 1 with `app_running` and the fix \"stop the app, then re-run\". CLI: `restore.py --list` and `restore.py <backup-id> [--dry-run] [--yes]`. A master-admin-only `POST /api/admin/backup` triggers the same code. Test: back up, change data, restore, compare row counts and checksums.\n"},{"oldText":"**Restore on HF**, where the app cannot be stopped from outside: a master_admin uploads or selects a backup through `POST /api/admin/restore-stage`, which verifies checksums and writes it to `DATA_DIR/restore-pending/`. On the next start, before the app serves requests, it detects that folder and saves a pre-restore copy. It then restores into temporary files and renames each DB into place atomically, and removes the folder. On any failure, the pre-restore copies stay live and the folder moves to `restore-failed-<ts>/` with an `error.txt`. `/api/health` and the Backups panel then show `restore_failed` with the reason. A failed restore is never retried silently on the next boot. The steps are written into `MPCP_DEPLOYMENT_GUIDE.md`.\n","newText":"**Restore on HF**, where the app cannot be stopped from outside: a master_admin uploads or selects a backup through `POST /api/admin/restore-stage`, which verifies checksums and writes it to `DATA_DIR/restore-pending/`. On the next start, before the app serves requests, it detects that folder and saves a pre-restore copy. It then restores into temporary files and runs `PRAGMA integrity_check` on each. It deletes or verifies the absence of every target's `-journal`, `-wal` and `-shm` file, because a stale hot journal would roll back into the restored file. It then renames all DBs into place as one all-or-nothing set and removes the folder. If any rename or check fails, every rename already done is reversed from the pre-restore copies. The folder then moves to `restore-failed-<ts>/` with an `error.txt`. A test injects a failure on the 2nd of 3 renames and asserts all DBs equal their pre-restore checksums. `/api/health` and the Backups panel then show `restore_failed` with the reason. A failed restore is never retried silently on the next boot. The steps are written into `MPCP_DEPLOYMENT_GUIDE.md`.\n"},{"oldText":"  - `MPCP_TRUSTED_PROXIES`: the number of trusted proxy hops, 0 locally and 1 on HF;\n","newText":"  - `MPCP_TRUSTED_PROXIES`: the number of trusted proxy hops, 0 locally and 1 on HF;\n  - `MPCP_COOKIE_SAMESITE` (`Lax` locally, `None` on HF), `MPCP_LOGIN_IP_MAX_ATTEMPTS` (50);\n"},{"oldText":"**Phase 0 gate:** no user can log in with the factory password; `git ls-files` shows no `.db`, `.key` or personal file; `.dockerignore` excludes them (verified with `docker build` if Docker is available, else by listing the build context); app restarted twice on the same `MPCP_DATA_DIR` keeps data; backup → change → restore test passes; restore-stage rejects a non-SQLite file, a file over 50 MB and a checksum mismatch; SEC-01 and DB-01 pass; the README quickstart runs on a fresh clone in under 5 minutes on Windows and Linux; every tool returns the documented exit codes and never blocks with stdin closed; browser check of the deploy-day path (logged out by key rotation → login → forced password change → release note → department picker for master_admin) and of the lockout copy. If OD3 confirms HF is production, `/api/health` after an HF Space restart shows the persistent `DATA_DIR` and data intact.\n","newText":"**Phase 0 gate:** no user can log in with the factory password; `git ls-files` shows no `.db`, `.key` or personal file; `.dockerignore` excludes them (verified with `docker build` if Docker is available, else by listing the build context); app restarted twice on the same `MPCP_DATA_DIR` keeps data; backup → change → restore test passes; restore-stage rejects a non-SQLite file, a file over 50 MB and a checksum mismatch; SEC-01 and DB-01 pass; the README quickstart runs on a fresh clone in under 5 minutes on Windows and Linux; every tool returns the documented exit codes and never blocks with stdin closed; browser check of the deploy-day path (logged out by key rotation → login → forced password change → release note → department picker for master_admin) and of the lockout copy. If OD3 confirms HF is production: `/api/health` after an HF Space restart shows `persistent: true` with data intact; login works both through the `huggingface.co/spaces/...` page and through the direct `*.hf.space` URL; and the measured proxy depth matches `MPCP_TRUSTED_PROXIES`. The 0.2 backups' SHA-256 values match the git blobs.\n"},{"oldText":"### Phase 1 — Integrity (3–4 weeks)\n","newText":"### Phase 1 — Integrity (4–5 weeks, re-estimated after the Eng review)\n"},{"oldText":"**1.1 Migration runner (D13).** `database/migrations/` with numbered Python migrations and a `schema_migrations` table in every DB. *(Built in Phase 0 step 0.5b.)* The runner runs at startup on `master.db` and every department DB, and on department creation. It takes a backup (0.9) first, **only when at least one migration is pending**, so restarts do not rotate out manual backups. It holds an exclusive SQLite lock on `DATA_DIR/.migrate.lock.db`, so two processes cannot migrate at once. Acquisition waits at most 30 s, then exits 1 with `migrate_lock_held` and the fix \"stop the other process\". The lock is released automatically if its holder dies, so stale locks cannot exist. With `MPCP_AUTO_MIGRATE=0`, startup refuses while migrations are pending, lists them and names `migrate.py --apply`. There are no down-migrations; rollback means restoring the pre-migration backup. The app is documented as single-worker until the WSGI change (N8). The runner asserts each DB is not in WAL mode (the default rollback journal is kept), which the cross-file transaction in 1.5 relies on. Each migration runs in one transaction per DB; on error that DB rolls back and startup stops with a clear message. Migration 0001 is the current full schema, including everything in the never-called `init_db()` plus `entry_date` and `status`, so `salesmarketing.db` and new departments become current. `init_db()` and the ad-hoc `_ensure_mpcp_status_columns` are retired. `tools/migrate.py --dry-run <copy-dir>` runs every pending migration against copies of the databases and reports per-DB changes and duplicate pre-check results without touching the originals.\n","newText":"**1.1 Migration runner (D13).** `database/migrations/` with numbered Python migrations and a `schema_migrations` table in every DB. *(Built in Phase 0 step 0.5b.)* The runner runs at startup on `master.db` and every department DB, and on department creation. It takes a backup (0.9) first, **only when at least one migration is pending**, so restarts do not rotate out manual backups. It holds an exclusive SQLite lock on `DATA_DIR/.migrate.lock.db`, so two processes cannot migrate at once. Acquisition waits at most 30 s, then exits 1 with `migrate_lock_held` and the fix \"stop the other process\". The lock is released automatically if its holder dies, so stale locks cannot exist. With `MPCP_AUTO_MIGRATE=0`, startup refuses while migrations are pending, lists them and names `migrate.py --apply`. `migrate.py --apply` also tries the app lock (0.9) and refuses with `app_running` while the app holds it. There are no down-migrations; rollback means restoring the pre-migration backup. The app is documented as single-worker until the WSGI change (N8). The runner asserts each DB is not in WAL mode (the default rollback journal is kept), which the cross-file transaction in 1.5 relies on. Each migration runs in one transaction per DB; on error that DB rolls back and startup stops with a clear message. Migration 0001 is the current full schema, including everything in the never-called `init_db()` plus `entry_date` and `status`, so `salesmarketing.db` and new departments become current. `init_db()` and the ad-hoc `_ensure_mpcp_status_columns` are retired. `tools/migrate.py --dry-run <copy-dir>` runs every pending migration against copies of the databases and reports per-DB changes and duplicate pre-check results without touching the originals.\n"},{"oldText":"- `deleted_at`, `deleted_by` on `mps`, `cps`, `employees`. `employees` is rebuilt (copy, drop, rename, inside the migration transaction, ids preserved) because its table-level `UNIQUE` on `emp_code` (app.py:328) cannot become partial any other way. The new partial unique index on `emp_code` applies where `deleted_at IS NULL`, so a soft-deleted or transferred-out code can be reused and a transfer back succeeds.\n","newText":"- `deleted_at`, `deleted_by` on `mps`, `cps`, `employees`. `employees` is rebuilt because its table-level `UNIQUE` on `emp_code` (app.py:328) cannot become partial any other way. The rebuild follows SQLite's documented 12-step procedure, with ids preserved:\n  1. Turn foreign keys off before `BEGIN`.\n  2. Create `employees_new` with explicit columns and copy the rows with explicit column lists.\n  3. Capture and recreate every index and trigger.\n  4. Drop the old table and rename `employees_new`.\n  5. Before commit, assert equal row counts and an equal id-set checksum. The new partial unique index on `emp_code` applies where `deleted_at IS NULL`, so a soft-deleted or transferred-out code can be reused and a transfer back succeeds.\n"},{"oldText":"- **Duplicate pre-check outcome.** `tools/migrate.py --dry-run` is run on copies of every live DB before deploy. Zero duplicates is a precondition of the 1a gate. Any duplicate found goes to the owner (OD11) and is resolved by hand before deploy, never merged automatically. If a duplicate still reaches startup, the runner stops that DB's migration, logs the duplicate rows, and the app refuses to start.\n","newText":"- **Duplicate pre-check outcome.** `tools/migrate.py --dry-run` is run on copies of every live DB before deploy. Production data may exist only on HF, so the 1a gate's dry run must use a backup taken from production. Either the owner fetches it through an owner-only, audited `GET /api/admin/backup/<id>/download` (master_admin, the one sanctioned download), or `POST /api/admin/migrate-dry-run` runs the dry run server-side and writes the CSV reports to `DATA_DIR/reports/`. Zero duplicates is a precondition of the 1a gate. Any duplicate found goes to the owner (OD11) and is resolved by hand before deploy, never merged automatically. If a duplicate still reaches startup, the runner stops that DB's migration, logs the duplicate rows, and the app refuses to start.\n"},{"oldText":"**1.4 Version history and effective-dated assignments.** New tables `mp_versions` and `cp_versions` (full row snapshot, changed_by, changed_at, reason). They are written in the same transaction as every MP or CP change, and seeded with one row per current item. New tables `cp_assignments` and `mp_assignments` (emp_id, responsibility = owner | reviewer | approver, is_primary, valid_from, valid_to) are seeded as follows. `cp_owners` ∪ `emp_cps` becomes CP responsibility `owner`, and `mp_owners` ∪ `emp_mps` becomes MP responsibility `owner`, with `is_primary = 0` until OD8 names the primary owner. No reviewer or approver rows are seeded. The legacy owner tables stay in sync during Phase 1 so the existing UI keeps working. Weight and structured target fields join the version tables in Phase 2.\n","newText":"**1.4 Version history and effective-dated assignments.** New tables `mp_versions` and `cp_versions` (full row snapshot, changed_by, changed_at, reason). They are written in the same transaction as every MP or CP change, and seeded with one row per current item. New tables `cp_assignments` and `mp_assignments` (emp_id, responsibility = owner | reviewer | approver, is_primary, valid_from, valid_to) are seeded as follows. `cp_owners` ∪ `emp_cps` becomes CP responsibility `owner`, and `mp_owners` ∪ `emp_mps` becomes MP responsibility `owner`, with `is_primary = 0` until OD8 names the primary owner. No reviewer or approver rows are seeded. The legacy owner tables stay in sync during Phase 1 so the existing UI keeps working. Sync runs one way only: the assignment tables win, and the legacy tables are rewritten from them. `/api/health` reports any mismatch. Weight and structured target fields join the version tables in Phase 2.\n"},{"oldText":"- **`tab_permissions` stays for UI tab visibility only.** The server never reads it for authorisation. Capabilities per role are defined in code, and the existing tab editor keeps working.\n","newText":"- **`tab_permissions` stays for UI tab visibility only.** The server never reads it for authorisation. Capabilities per role are defined in code, and the existing tab editor keeps working.\n- **User → employee link by id, not code.** Migration 0003 adds `users.employee_id` (and, from 1b, `users.person_id`), backfilled from the current `users.emp_code` match among active employees; ambiguous matches go to OD11. Read scope, ownership checks and imports use the id, never the reusable `emp_code`. Imports that update on `emp_code` match only active (non-deleted) rows.\n"},{"oldText":"  A test enumerates `app.url_map` and fails if any route has no marker, so no future route can ship unprotected.\n","newText":"  A test enumerates `app.url_map` and fails if any route has no marker, so no future route can ship unprotected. A second test asserts that every `@login_only` route is either read-only (GET) or limited to the user's own data. The only `@login_only` mutation allowed is `POST /change_password` for the user's own password. A third test asserts the app never emits `Access-Control-Allow-*` headers. Multipart import uploads also go through `apiFetch()`.\n"},{"oldText":"- **Login:** 5 failed attempts per username lock it for 15 minutes (OD9). Counters live in `users.failed_logins` / `users.locked_until`. Attempts on unknown usernames go to the `login_attempts` table, keyed by client IP, with the same threshold. The per-IP limit applies to known usernames too, so the visible behaviour cannot reveal which usernames exist. Client IP comes from Werkzeug `ProxyFix` with exactly one trusted hop (the HF proxy), set by `MPCP_TRUSTED_PROXIES` (default 0 for local runs). Locks always expire after 15 minutes, so no one can permanently lock out `admin`. A master_admin can clear any lock from the admin panel, and `tools/unlock_user.py <username>` clears one from the server shell. Each attempt is audited.\n- **CSRF:** per-session token on all `/admin` form posts. JSON API calls require the `X-Requested-With` header plus `SameSite=Lax`. In `index.html`, one `apiFetch()` wrapper adds the header, and all 30 `fetch(` calls (only 2 send it today) are routed through it. A test greps `index.html` for any bare `fetch(` outside the wrapper.\n","newText":"- **Login:** 5 failed attempts per username lock it for 15 minutes (OD9). Counters live in `users.failed_logins` / `users.locked_until`. Attempts on unknown usernames go to the `login_attempts` table, keyed by client IP. The per-IP limit is deliberately much higher than the per-username limit: `MPCP_LOGIN_IP_MAX_ATTEMPTS`, default 50 per 15 minutes, because all staff may share one office NAT address. It applies to known and unknown usernames alike, so behaviour does not reveal which usernames exist. A correct password for a different username from the same IP is never blocked by another user's failures. For a known username, repeated lockouts add a progressive delay instead of extending the lock indefinitely. Client IP comes from Werkzeug `ProxyFix` with exactly one trusted hop (the HF proxy), set by `MPCP_TRUSTED_PROXIES` (default 0 for local runs). Locks always expire after 15 minutes, so no one can permanently lock out `admin`. A master_admin can clear any lock from the admin panel, and `tools/unlock_user.py <username>` clears one from the server shell. Each attempt is audited.\n- **CSRF:** the synchronizer token from 0.5 protects every mutating request, both `/admin` form posts (hidden field) and JSON API calls (`X-CSRF-Token`). A missing or wrong token gets 403 `csrf_failed`. `X-Requested-With` stays as defence in depth. In `index.html`, one `apiFetch()` wrapper adds both headers, and all 30 `fetch(` calls (only 2 send it today) are routed through it. A test greps `index.html` for any bare `fetch(` outside the wrapper.\n"},{"oldText":"**1.7 Verified Nepali calendar (D8, N2).** `services/calendar_service.py` converts AD↔BS from a month-length data table, not from AD month names. The data source follows OD5. Recommended: the `nepali-datetime` package as the source, after confirming on PyPI that it is maintained and covers BS 2075–2100. Every month boundary for FY 2081-82 to 2083-84 is cross-checked against an official calendar by the owner. FY = BS year starting 1 Shrawan; quarters follow the manual's mapping. `/api/fy_from_date`, `/api/bs_today`, Quick Entry and imports switch to it. Dates outside the data range are rejected, never defaulted. Tests: first and last day of every BS month in three FYs (72 dates) plus 14–17 July of 2024–2027. If the package is chosen, it is pinned in `requirements.txt` in this step.\n","newText":"**1.7 Verified Nepali calendar (D8, N2).** `services/calendar_service.py` converts AD↔BS from a month-length data table, not from AD month names. The data source follows OD5. Recommended: the `nepali-datetime` package as the source, after confirming on PyPI that it is maintained and covers BS 2075–2100. Every month boundary for FY 2081-82 to 2083-84 is cross-checked against an official calendar by the owner. FY = BS year starting 1 Shrawan; quarters follow the manual's mapping. `/api/fy_from_date`, `/api/bs_today`, Quick Entry and imports switch to it. Dates outside the data range are rejected, never defaulted. Tests: first and last day of every BS month in three FYs (72 dates); 14–17 July of 2024–2027; and dates one day outside the table's range at both ends, which are rejected (including in imports with historical dates). If the package is chosen, it is pinned in `requirements.txt` in this step.\n"},{"oldText":"**1.9 Race-free submission write (D5, part of D9, part of D1).** `services/submission_service.write_result()` validates employee, CP (exists, active, not deleted), assignment (submitter owns the CP, or holds `perf.submit.any`) and FY lock. It then writes inside `BEGIN IMMEDIATE` with `INSERT … ON CONFLICT(emp_id, cp_id, period_key) DO UPDATE`. Mode `add` keeps today's intended \"accumulate daily entries into the month\" behaviour, now atomic. Mode `replace` is a correction. It applies when `overwrite` is sent, needs `perf.edit` and is audited with old and new values. `overwrite` without `perf.edit` is rejected with HTTP 403 and nothing is written; it never falls back to add mode. Explicit status overrides (C, NC, NA) are stored as given, with NA stored as NA. The C/NC formula itself is unchanged until Phase 2. Every mutating submission carries an `Idempotency-Key` (a UUID per form submission, generated by `apiFetch()`). `write_result()` records keys for 24 hours and returns the original result on replay, so a retry, a lost response or a resubmit never adds twice. Only `busy`, raised before the write starts, is retried automatically.\n","newText":"**1.9 Race-free submission write (D5, part of D9, part of D1).** `services/submission_service.write_result()` runs its checks in a fixed order: capability (`perf.submit.any` short-circuits the ownership checks, so admins without an employee link can enter results), then the user→employee link (`not_linked`), then the CP (exists, active, not deleted), then ownership (`not_owner`), then the FY lock. It then writes inside `BEGIN IMMEDIATE` with `INSERT … ON CONFLICT(emp_id, cp_id, period_key) DO UPDATE`. Mode `add` keeps today's intended \"accumulate daily entries into the month\" behaviour, now atomic. Mode `replace` is a correction. It applies when `overwrite` is sent, needs `perf.edit` and is audited with old and new values. `overwrite` without `perf.edit` is rejected with HTTP 403 and nothing is written; it never falls back to add mode. Explicit status overrides (C, NC, NA) are accepted only in replace mode and stored as given, with NA stored as NA. The C/NC formula itself is unchanged until Phase 2. `write_result()` rejects a NULL `emp_id`, `cp_id` or `period_key`, because NULL keys never conflict on the unique index and would create parallel rows.\n\n**Add-mode merge rules.**\n- `total`, `compliant` and `non_compliant` accumulate.\n- `pct_compliant`, `pct_nc` and the computed status are recomputed from the accumulated counts.\n- `actual_val` keeps today's behaviour (the larger value).\n- `target_val` is taken from the CP at write time.\n- Notes are appended with a date prefix.\n- An explicit C/NC/NA override in an add-mode entry is rejected with 400 `override_requires_replace`; overrides are set only through replace mode.\n\nEvery mutating submission carries an `Idempotency-Key` (a UUID per form submission, generated by `apiFetch()`). `write_result()` stores keys in the department DB table `idempotency_keys(user_id, key, body_sha256, response_json, created_at)` with `UNIQUE(user_id, key)`. The key row is inserted in the same `BEGIN IMMEDIATE` transaction as the perf write, which closes the race between two identical in-flight requests.\n- A replay with the same body returns the stored response.\n- A replay with a different body returns 422 `idempotency_key_reused`.\n- Keys older than 24 hours are purged at startup.\n\nSo a retry, a lost response or a resubmit never adds twice. Only `busy`, raised before the write starts, is retried automatically.\n"},{"oldText":"- `perf_record` PUT: replace; needs `perf.edit`. If fy, month, employee or CP changes, `assert_writable` runs on both the old and the new FY. If the new key already holds a row, the PUT is rejected with 409.\n","newText":"- `perf_record` PUT: replace; needs `perf.edit`. If fy, month, employee or CP changes, `assert_writable` runs on both the old and the new FY, and both checks, the move and both audit entries happen inside one `BEGIN IMMEDIATE` transaction. If the new key already holds a row, the PUT is rejected with 409.\n"},{"oldText":"**1.10 Audit service (D22).** `log_audit` gains `dept_code`, `entity`, `old_value`, `new_value` and `reason`. It is called for MP/CP create, edit and delete, assignment changes, every performance write and correction, FY lock and unlock, user and permission changes, imports (per row outcome summary) and transfers. For destructive and replace writes (perf row and bulk delete, replace mode, whole-FY delete, hard delete, Restore, transfer), the audit row is written through `log_audit(conn=…)` on the same connection with `master.db` attached, inside the same transaction. If the audit write fails, the whole change rolls back and the request returns 500 `audit_failed`. For non-destructive writes, an audit failure is logged to stderr with the request id. There is no route that edits or deletes audit rows, and none is added.\n","newText":"**1.10 Audit service (D22).** `log_audit` gains `dept_code`, `entity`, `old_value`, `new_value` and `reason`. It is called for MP/CP create, edit and delete, assignment changes, every performance write and correction, FY lock and unlock, user and permission changes, imports (per row outcome summary) and transfers. For destructive and replace writes (perf row and bulk delete, replace mode, whole-FY delete, hard delete, Restore, transfer), the audit row is written through `log_audit(conn=…)` on the same connection with `master.db` attached, inside the same transaction. If the audit write fails, the whole change rolls back and the request returns 500 `audit_failed`. SQL in attached transactions always qualifies names (`master.audit_log`, `main.perf`). These transactions stay short and take the master.db lock only for destructive paths. A long import in department A must make a concurrent delete in department B return 503 `busy` within the busy timeout, never hang. For non-destructive writes, an audit failure is logged to stderr with the request id. There is no route that edits or deletes audit rows, and none is added.\n"},{"oldText":"  - `password_change_required`, `dept_required`, `locked_account`\n","newText":"  - `password_change_required`, `dept_required`, `locked_account`\n  - `csrf_failed`, `not_linked`, `override_requires_replace`, `idempotency_key_reused`, `audit_failed`\n"},{"oldText":"- **Persistence warning.** master_admin sees a warning banner when `/api/health` reports a sentinel younger than the last restart, meaning the data directory may not be persistent.\n","newText":"- **Persistence warning.** master_admin sees a warning banner when `/api/health` reports `persistent: false`, meaning the data directory may not be persistent.\n"},{"oldText":"- Migrations 0003+ dry-run on a copy of the live databases, then applied to a second copy, with before and after row counts equal per table.\n","newText":"- Eng tests:\n  - a user is created after migration 0002;\n  - no positional INSERT remains;\n  - a failure injected mid-migration leaves the DB unchanged;\n  - a staged restore after an app kill with a stale journal ends all-or-nothing;\n  - one user's wrong passwords from the office IP never block another user's correct login;\n  - a reused emp_code after a soft delete does not widen any staff read scope;\n  - two parallel identical Idempotency-Key requests write once;\n  - an admin with no employee link completes Quick Entry;\n  - a cross-department lock-contention case returns 503;\n  - the employees rebuild preserves row counts and the id checksum.\n- Migrations 0003+ dry-run on a backup taken from production (not only a local copy), then applied to a second copy, with before and after row counts equal per table and an empty schema diff.\n"},{"oldText":"| OD3 | Is the HF Space the production deployment, with persistent storage on? Who sets its secrets? **Must be resolved before Phase 0 starts.** | Owner confirms |\n","newText":"| OD3 | Is the HF Space the production deployment, with persistent storage on? Who sets its secrets? Will users open it through the huggingface.co page (iframe) or the direct `*.hf.space` URL? **Must be resolved before Phase 0 starts.** | Owner confirms; if HF, use `SameSite=None; Secure` plus synchronizer CSRF tokens |\n"}]} -->

### Eng review (Phase 3) — required gate

**Scope Challenge.** The plan touches far more than 8 files and adds 4 services (`permission_service`, `calendar_service`, `submission_service`, `audit_service`), so the complexity selector fires.
- **Files:** app.py, index.html, config.py, `database/` (connection, runner, migrations 0001–0003+), `services/` ×4, `tools/` ×6, `tests/`, Dockerfile, `.dockerignore`, `.gitignore`, the workflow, README, docs ×4. That is an estimated 30+ files.
- **Structure question** (`plan-eng-review-structure`): auto-decided **Original arrangement** (decision 35, P2: never reduce scope; P5: one service per owned concern). A smaller arrangement that folds the services into app.py would keep the scope but recreate the duplicated-rule problem the audit found (D10, D4).
- Pending remedies not decided here: none.
- Scope Challenge result: **scope accepted as-is**.

What already solves each sub-problem: see the CEO 0B table. Additionally, stdlib `sqlite3` provides backup, `BEGIN IMMEDIATE` and exclusive locks [Layer 1], and Werkzeug provides ProxyFix [Layer 1]. No new dependency is needed except the calendar package.

**Reality rows (Eng)**
- REALITY: premise-table finding unverified=2 (P5 calendar coverage BS 2075–2100; P6 HF production), see CEO premise table PHASE_0_AND_PHASE_1_IMPLEMENTATION_PLAN.md:230-239
- REALITY: already-done pass origin/main commits 546d221 and 17a9dc7 touch index.html only; no planned fix already merged app.py:1
- REALITY: surface-check pass the 11 routes named in the plan exist (e.g. app.py:1333 `/api/perf/quick`, app.py:4893 `/admin/users/<uid2>/reset`); the 20+ positional INSERT sites were confirmed by grep app.py:223
- REALITY: binding-decisions pass no recorded branch decisions; the plan's OD table is the binding set app.py:1
- REALITY: numbers pass 30+ positional INSERTs [measured: grep app.py:202-4859]; 103 routes [measured: app.py:688-4960]; 0 perf rows [measured: DATABASE_AND_DATA_MIGRATION_RISK.md:10]; effort figures [estimated]
- REALITY: deferred-asks pass no linked issue app.py:1
- REALITY: pr-count finding three merges (Phase 0, 1a, 1b) against a default of one per wave; the extra review queue is accepted for earlier P0 delivery app.py:1
- REALITY: transaction-semantics finding Python sqlite3 implicit-transaction and executescript behaviour addressed in 0.5c; crash test added app.py:394

**Dual voices:** Claude subagent completed, INPUT `e6f62cfd…` matches. Codex not installed, so outside coverage is unavailable **[single-model]**.

```
ENG DUAL VOICES — CONSENSUS TABLE:
  Dimension                           Claude            Codex  Consensus
  1. Architecture sound?               Yes, gaps (C1–C3)  N/A    N/A
  2. Test coverage sufficient?         No → fixed         N/A    N/A
  3. Perf risks + budget/bench named?  Partly (H5)        N/A    N/A
  4. Security threats covered?         No (C4, H1, H2)    N/A    N/A
  5. Error paths handled?              Partly (C3, H3)    N/A    N/A
  6. Deployment risk manageable?       Yes after fixes    N/A    N/A
Single-voice criticals: C1, C2, C3, C4, all fixed in the plan.
```

**Section 1 — Architecture**

```
                    ┌───────────── index.html (apiFetch: CSRF token, Idempotency-Key, error mapping)
                    ▼
 Flask app.py routes ── markers ── permission_service ── capabilities(role) + users.employee_id
        │                                   │
        ├── submission_service.write_result ─┼── calendar_service (BS table, assert_writable)
        │        │ BEGIN IMMEDIATE (dept DB) │
        │        └── idempotency_keys, perf  └── audit_service(conn) ── ATTACH master.db (destructive only)
        ├── database/connection (per-request conns, busy_timeout)
        └── database/runner ─ .migrate.lock.db ─ migrations 0001.. (explicit BEGIN/COMMIT, named columns)
 tools/* (shared argparse base) ── same services; restore/migrate check .app.lock.db
```

Two shapes compared:
- **A (chosen):** services that own one concern each.
- **B:** a single `domain.py` with all rules.

A hides lock, calendar and permission policy behind small interfaces: `assert_writable`, `write_result`, `requires`. B leaks the transaction rules into routes.

Red-flag screen:
- **Two ways to do one task:** the five perf write paths. Fixed: all go through `write_result`.
- **Hand-synced list:** legacy owner tables vs assignments. Fixed: one-way sync plus a health check.
- **Split ownership:** `get_master_conn` defined twice. Fixed in 0.5c.

**Findings**
- `[CRITICAL] (confidence: 9/10) app.py:223` — `db.execute("INSERT INTO users VALUES(?,?,?,?,?,?,?,?,?)"`: positional inserts break after column-adding migrations (C1). Accepted → 0.5c.
- `[CRITICAL] (confidence: 8/10) app.py:394` — `db.executescript(SCHEMA)`: implicit commit breaks migration atomicity (C2). Accepted → 0.5c.
- `[CRITICAL] (confidence: 7/10)` 0.9 staged restore: hot journals and partial renames (C3). Accepted → 0.9.
- `[CRITICAL] (confidence: 6/10)` — medium confidence; verify on the real Space. Lax cookies inside the HF iframe (C4). Accepted → 0.5 cookies plus CSRF tokens; OD3 extended.

**Section 2 — Code quality**
- `[INFORMATIONAL] (confidence: 9/10) app.py:60,3952` — `def get_master_conn():` is defined twice. Accepted → 0.5c.
- `[INFORMATIONAL] (confidence: 8/10)` — the users→employee link uses the reusable `emp_code` (H2). Accepted → `users.employee_id`.
- `[INFORMATIONAL] (confidence: 7/10)` — the order of checks in `write_result` was undefined (H6). Accepted.
- `[INFORMATIONAL] (confidence: 7/10)` — add-mode merge rules were undefined (M3); NULL keys bypassed the unique index (M2). Accepted.

**Section 3 — Tests** (framework: none in repo; pytest planned in 0.10; `TESTFILES:0`)

```
CODE PATHS                                         USER FLOWS
[+] database/runner                                [+] Deploy day
  ├── [GAP→planned] mid-migration failure rollback   ├── [GAP→planned][→E2E] rotate key→login→change pw→picker
  ├── [GAP→planned] schema diff by name              └── [GAP→planned][→E2E] HF iframe login (OD3)
  └── [GAP→planned] lock timeout                   [+] Quick Entry
[+] submission_service.write_result                  ├── [GAP→planned][→E2E] add then replace, totals shown
  ├── [GAP→planned] CONC-01 real threads             ├── [GAP→planned] double submit / idempotent replay
  ├── [GAP→planned] parallel same key                └── [GAP→planned] admin without employee link
  ├── [GAP→planned] NULL key rejected              [+] Imports
  └── [GAP→planned] check order per role             └── [GAP→planned][→E2E] mixed outcomes table
[+] restore / restore-stage                        [+] Login
  ├── [GAP→planned] 2nd-of-3 rename failure          ├── [GAP→planned] office NAT: other user unaffected
  └── [GAP→planned] stale hot journal                └── [GAP→planned] lockout copy, no enumeration
[+] audit_service(conn)                            [+] Delete flows
  └── [GAP→planned] audit failure rolls back         └── [GAP→planned][→E2E] typed confirm, backup, restore
[+] permission markers / CSRF / CORS
  └── [GAP→planned] route coverage, login_only read-only, no CORS headers
COVERAGE: 0/27 paths tested today (no test suite exists); 27/27 have planned tests in the gates
```

Every gap has a planned test in a gate (accepted, decision 37). No test is retired, because no suite exists. The test plan artifact is written to `~/.gstack/projects/nnivog-MPCP/`.

**Section 4 — Performance**
- `[INFORMATIONAL] (confidence: 7/10)` — destructive writes serialise on the master.db lock across departments (H5). At 38 employees and 2 users the scale is negligible. Accepted: qualified names, short transactions and a contention test returning 503.
- `[INFORMATIONAL] (confidence: 6/10)` — `/api/health` opens every DB on each call. Medium confidence; verify the size later. Deferred to TODOS (cache when there are more than 10 departments).
- Budget: Quick Entry write p99 under 200 ms locally [estimated]. No hot path beyond row counts in the tens.

**Failure modes registry (Eng)**

```
CODEPATH               | FAILURE                         | RESCUED | TEST | USER SEES           | LOGGED
migration 0002+        | positional INSERT column count  | Y       | Y    | n/a (prevented)     | Y
migration step         | executescript implicit commit   | Y       | Y    | startup error       | Y
staged restore         | hot journal / partial rename    | Y       | Y    | restore_failed      | Y
HF login               | cookie dropped in iframe        | Y       | E2E  | login works         | Y
login                  | office NAT lockout              | Y       | Y    | other users fine    | Y
idempotency            | parallel duplicate              | Y       | Y    | one write           | Y
0.2 extraction         | PowerShell re-encode            | Y       | gate | n/a (operator step) | Y
```

0 critical gaps.

**NOT in scope (Eng):** a WSGI multi-worker server (N8); Postgres; `/api/health` caching; a CI workflow (DX decision 33).

**What already exists:** stdlib sqlite3 (backup, transactions, locks), Werkzeug ProxyFix, `require_role`, `log_audit`, `perf_emp_filter`, `_migrate` content (folded into 0001).

**Worktree parallelization:** after Phase 0, two lanes can run in parallel.
- **Lane A:** calendar_service (1.7), with no dependency on the others.
- **Lane B:** permission_service plus routes (1.6).

Both then wait for `submission_service` (1.9), which needs 1.2 and 1.8. Execution: Phase 0 sequential → launch A + B → merge → 1.2/1.3 → 1.8/1.9 → 1.14 UI → 1a gate → 1b. Conflict flag: app.py is shared by every lane, so routes are edited in separate commits per area.

**Completion summary (Eng)**
- Step 0: scope accepted as-is (original arrangement).
- Reality rows: 8/8 applicable rows; 2 premises unverified.
- Architecture: 4 issues (C1–C4). Code quality: 4. Tests: diagram produced, 27 gaps, all planned. Performance: 2.
- Failure modes: 0 critical gaps. TODOS: 6 items written. Unresolved decisions: 0 in this review (OD1–OD11 are owner decisions at the gate).
- Outside voice: codex unavailable (not installed). Parallelization: 2 lanes, 2 parallel / 5 sequential. Lake Score: N/A.

<!-- autoplan-accepted:eng -->
- Step 0.5c (Phase 0) covers:
  - conversion of every positional `INSERT … VALUES` (about 30 sites) and every index-based row read on altered tables to named columns, with a grep test;
  - runner connections with `isolation_level=None`, explicit `BEGIN IMMEDIATE`/`COMMIT` per migration, no `executescript` inside migrations, and PRAGMA/ATTACH before BEGIN, with a mid-migration failure test asserting an unchanged checksum and `schema_migrations`;
  - a per-DB schema identity check by name, with the dry run printing the diff and the gate requiring it empty;
  - a single `get_master_conn`;
  - the stated threading model: per-request connections, the lock connection never used by handlers, and concurrency tests on real threads.

  Verify: those tests pass at the Phase 0 gate.
- Step 0.5: `MPCP_COOKIE_SAMESITE` (Lax locally, None plus Secure on HF), with a synchronizer CSRF token on every mutating request sent as `X-CSRF-Token` by `apiFetch()`, rejection with `csrf_failed`, and `X-Requested-With` kept. Verify: the HF gate browser check of login through the huggingface.co page and the direct URL, plus a CSRF rejection test.
- Step 0.9 restore:
  - integrity check of temp files;
  - removal or absence check of `-journal`, `-wal` and `-shm`;
  - all-or-nothing renames, reversed from pre-restore copies on any failure;
  - pinned pre-migration and pre-restore backups outside the keep-30.

  Verify: the 2nd-of-3 rename failure test and the stale-journal test.
- Step 0.2: extraction via `git cat-file blob` from Git Bash with SHA-256 matching the blob. Verify: checksums recorded at the Phase 0 gate.
- Steps 0.1 and 0.4: a `git diff --stat` check of all remote-changed files; the purge runs before 0.3, after which the repo is re-cloned and 0.1/0.3 are re-applied on the purged base. Verify: the git log shows that order.
- Step 0.5 and `/api/health`: `persistent: true|false|unknown` by the process-start rule, plus the `remote_addr`/XFF echo to measure proxy depth. Verify: the health test and the HF gate.
- Step 1.1: `migrate.py --apply` refuses while the app lock is held. Verify: a test.
- Step 1.2:
  - the employees rebuild by SQLite's 12-step procedure, with index and trigger recreation and row-count plus id-checksum assertions;
  - the production dry run uses a backup taken from production, via the owner-only audited download or `POST /api/admin/migrate-dry-run`;
  - `users.employee_id` (later `person_id`) is backfilled, with read scope and ownership by id and active-row matching in imports.

  Verify: the rebuild test, the gate dry-run citation and the reused-emp_code test.
- Step 1.6:
  - the per-IP limit is `MPCP_LOGIN_IP_MAX_ATTEMPTS` (50 per 15 minutes) and never blocks another user's correct password;
  - a progressive delay applies on repeated lockouts;
  - marker tests require `@login_only` routes to be read-only or self-scoped (only `POST /change_password` mutates);
  - a test asserts no CORS headers are emitted, and multipart uploads go through `apiFetch`.

  Verify: those tests.
- Step 1.9:
  - check order: capability → link → CP → ownership → FY lock;
  - NULL keys are rejected;
  - add-mode merge rules: counts accumulate, percentages and status are recomputed, `actual_val` takes the max, `target_val` comes from the CP, notes are appended, and an override in add mode returns 400 `override_requires_replace`;
  - the `idempotency_keys` table has `UNIQUE(user_id, key)` and is written in the same transaction; a different body returns 422 `idempotency_key_reused`, and keys are purged after 24 hours;
  - a key-changing PUT locks both FYs and writes both audit entries in one transaction.

  Verify: the parallel-key, admin-without-link and merge-rule tests.
- Step 1.10: qualified names in attached transactions, short destructive-only master.db locking, and a cross-department contention test expecting 503 `busy`. Verify: that test.
- Step 1.4: one-way legacy sync (assignments win), with mismatches reported by `/api/health`. Step 1.7: out-of-range dates at both ends are rejected. Verify: those tests.
- New env vars (`MPCP_COOKIE_SAMESITE`, `MPCP_LOGIN_IP_MAX_ATTEMPTS`) and error codes (`csrf_failed`, `not_linked`, `override_requires_replace`, `idempotency_key_reused`, `audit_failed`) are documented. Estimates are raised to Phase 0 at 6–8 days and Phase 1 at 4–5 weeks. Verify: present in the 0.13 table and the 1.14 catalogue.
<!-- /autoplan-accepted:eng -->

<!-- AUTONOMOUS DECISION LOG -->
## Decision Audit Trail

| # | Phase | Decision | Classification | Principle | Rationale | Rejected |
|---|-------|----------|----------------|-----------|-----------|----------|
| 1 | CEO | Mode SELECTIVE EXPANSION | Mechanical | autoplan override | Required by /autoplan | other modes |
| 2 | CEO | Split Phase 1 into checkpoints 1a/1b, same scope | Taste | P6, P5 | P0 fixes merge earlier; no coverage lost | A single gate; C unify DB now |
| 3 | CEO | Accept E1 provisional-scores banner | Mechanical | P2 | In blast radius, <1 day | — |
| 4 | CEO | Accept E2 health endpoint | Mechanical | P2 | Verifies Phase 0 gate | — |
| 5 | CEO | Accept E3 migration dry-run tool | Mechanical | P2 | Verifies Phase 1 gate | — |
| 6 | CEO | Defer E4 security panel | Mechanical | P3 | E2 covers it | — |
| 7 | CEO | Defer E5 scheduled backup | Taste | P3 | Not an acceptance criterion; multi-worker risk | Add now |
| 8 | CEO | Defer E6 audit log viewer to Phase 3 | Mechanical | P3 | Outside blast radius | — |
| 9 | CEO | Accept E7 reconcile `origin/main` before branching | Mechanical | P1 | Remote is 2 commits ahead | — |
| 10 | CEO | Apply all 26 spec-review iteration-1 fixes | Mechanical | P1 | Completeness/data-loss fixes, no new scope | — |
| 11 | CEO | Apply all 16 spec-review iteration-2 fixes | Mechanical | P1 | Same | — |
| 12 | CEO | Apply all 15 spec-review iteration-3 fixes; keep `import_perf` skip-existing semantics | Mechanical | P1, P4 | Preserves existing behaviour instead of an unapproved change | Switch import_perf to replace |
| 13 | CEO | 0H scope-document approval: A) approve and continue | Mechanical | P6 | Documents reflect every decision; 15 iteration-3 fixes verified, spec not re-verified (flagged at gate) | B revise, C pause |
| 14 | CEO | F1 defer 1.4/1.5 until real data exists → keep in Phase 1, surface at gate (TD-B) | Taste | User direction, P1 | Owner's brief explicitly requires them in Phase 1 | Defer now |
| 15 | CEO | F2 unify DB now vs per-department files → keep per-department default, surface at gate (TD-A) | Taste | P3 (blast radius), user direction | Brief says evaluate before migrating; cost of unifying is lowest now, so the owner should decide | Unify now without approval |
| 16 | CEO | F4 resolve OD3 before Phase 0; hosting alternative at gate (TD-C) | Taste | P6 | HF-specific work depends on it | Proceed on assumption |
| 17 | CEO | F5 OD2 default → purge regardless | Mechanical | P1 | Personal data committed; visibility unverified | Rotate only |
| 18 | CEO | F7 scoring policy in parallel; F8 banner date; F11 SQLite rationale; F13 adoption measure; master_admin flag | Mechanical | P1, P5 | Cheap, in blast radius | — |
| 19 | CEO | F9 cut test ceremony | Mechanical | P1 | Reviewer's kept tests = the gates' tests | Cut |
| 21 | Design | Skip mockups | Taste | P6, P3 | Small state/message changes in an established app; a paid board would block the pipeline | Generate mockups |
| 22 | Design | Add 0.12 Phase 0 screens (password change, lockout copy, release note, department picker) | Mechanical | P5, P1 | Every user meets these on deploy day | — |
| 23 | Design | Add 1.14 UI contract (error catalogue, apiFetch behaviour, lock state, add-vs-replace, import results, confirm dialog, restore, capabilities, empty states, banner placement, panels) | Mechanical | P5, P1 | Structural gaps; reuses existing components | — |
| 24 | Design | Add 1.15 transfer dialog to 1b | Mechanical | P1 | Endpoint without a UI is unusable | — |
| 25 | Design | Owner data-issue review via CSV, not an in-app view | Mechanical | P5 | Smallest working version | In-app viewer |
| 26 | Design | Defer DESIGN.md / design consultation | Taste | P3 | Outside blast radius | Run now |
| 27 | Design | Defer accessibility for the whole app (focus order, aria-live, 44 px) | Taste | P3 | Piecemeal a11y on new dialogs only would be inconsistent | Fix new dialogs only |
| 28 | DX | Mode DX POLISH; persona = owner-developer + AI agent; TTHW target Competitive <5 min | Mechanical | override, P6, P5 | Existing product; agent implements it | EXPANSION/TRIAGE |
| 29 | DX | Fix 3 CAP4s (atomic audit for destructive writes, --yes/no prompts, bounded migrate lock) | Mechanical | P1 | Agent-ready error contract | — |
| 30 | DX | Replace .app.pid / file locks with SQLite exclusive lock DBs | Mechanical | P5, reuse ladder (stdlib) | Cross-platform, auto-release; no new deps | portalocker/psutil |
| 31 | DX | Idempotency-Key for add mode | Mechanical | P1 | Prevents double-add on retry | Accept risk |
| 32 | DX | RFC 9457 problem+json with code/details extensions | Taste | P1 vs P5 | Standard channel; compatible with 1.14 contract | Keep custom shape |
| 33 | DX | Defer CI workflow for Windows/Linux tests | Taste | P3 | Outside blast radius; local gate covers both OSes | Add CI now |
| 34 | DX | Separate tools/*.py with shared argparse base, not `python -m mpcp` | Taste | P5 | Smaller change, same contract | Single entry point |
| 35 | Eng | Complexity selector: keep original service arrangement | Mechanical | P2, P5 | Folding services back recreates duplicated rules (D4, D10) | Smaller arrangement |
| 36 | Eng | Fix C1–C3 (named INSERTs, explicit transactions, restore atomicity) | Mechanical | P1 | Data-integrity blockers | — |
| 37 | Eng | Accept all 27 planned test gaps into gates | Mechanical | P1 | No suite exists; every new path needs proof | Defer some |
| 38 | Eng | C4: SameSite=None+Secure on HF with synchronizer CSRF tokens | Taste | P1 vs P5 | Users likely open via the huggingface.co page; Lax would loop login | Require direct *.hf.space URL only |
| 39 | Eng | H1–H8 and M1–M10 fixes | Mechanical | P1, P5 | In blast radius, specified mechanisms | — |
| 40 | Eng | Defer /api/health caching | Mechanical | P3 | Negligible at current scale | Cache now |
| 41 | Eng | Write TODOS.md with deferred items from all phases | Mechanical | autoplan rule | Eng runs last and collects deferrals | — |
| 20 | CEO | Section gaps → step 1.13 (busy_timeout, generic 500, restore-stage limits, double-submit, inactive-dept transfer, audit index, named reasons) | Mechanical | P1, P2 | In blast radius, <1 day each | — |
