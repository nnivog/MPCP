# MPCP operator runbook

All commands run from the project folder. Add `--data-dir <dir>` when the data is not in `./data`
(or set `MPCP_DATA_DIR`). Every tool supports `--json`.

## Start and stop

```bash
python app.py            # applies pending migrations (after a pinned pre-migration backup), then serves
```

Only one app process may use a data directory: it holds `DATA_DIR/.app.lock.db` while running.
Stop it with Ctrl+C. Startup failures print a code, the cause, the fix and (for migrations) a log path;
see `docs/errors.md`.

## Backups

```bash
python tools/backup.py                 # manual backup
python tools/backup.py --list
```

Backups live in `DATA_DIR/backups/<id>/` with `manifest.json` (SHA-256 per file). 30 routine/manual
backups are kept; pre-migration, pre-restore and pre-delete backups are pinned. Copy the backups
folder off the machine regularly (scheduled backups are not built yet; see TODOS.md).

## Restore (local)

```bash
# stop the app first
python tools/restore.py --list
python tools/restore.py <backup-id> --dry-run
python tools/restore.py <backup-id> --yes
```

The restore verifies checksums, takes a pre-restore backup, then replaces all databases or none.

## Restore when the app cannot be stopped from outside (hosted)

Admin panel → Backups → Stage restore: upload `manifest.json` and the `.db` files of one backup.
They are verified and written to `DATA_DIR/restore-pending/`. Restart the app: before serving, it
restores all-or-nothing. On failure the old data stays live, the folder becomes
`restore-failed-<ts>/` with `error.txt`, and `/api/health` reports `restore_failed`. It is never
retried silently.

## Migrations

```bash
python tools/migrate.py --status
python tools/migrate.py --dry-run           # on copies; reports changes, duplicates and schema diff
python tools/migrate.py --apply             # app must be stopped (or just start the app)
```

There are no down-migrations: roll back by restoring the pre-migration backup. If `duplicates_found`
appears, open `DATA_DIR/reports/duplicates-<db>.csv`, resolve each row by hand (OD11), and dry-run again.
Rows the migration could not resolve are listed in each department DB's `migration_report` table.

## Scoring: the per-CP review and the rescore

`m0008` added the structured CP definition but **assigned no tolerance** — there is no default
anywhere (`MPCP_SCORING_POLICY.md` 3.2, OD-S1 c), so a CP without one records results and
produces no score. Completing that review, and then bringing the stored figures up to date, is
a three-step operator task:

```bash
python tools/rescore.py --review            # every CP still missing a rule, or only guessed
python tools/rescore.py --dry-run           # what --apply would change; writes nothing
python tools/rescore.py --apply --yes       # writes it, after a pinned pre-rescore backup
```

`--review` exits 3 while any live CP has no tolerance. `--apply` refuses in that state too:
rescoring then would replace real C/NC verdicts with "not scored" before the rules they are
waiting for exist. Roll back by restoring the `pre-rescore` backup, which rotation keeps.

The dashboard's "Scores are provisional" banner says which of the two is outstanding, and
disappears once every tolerance is set and every stored result has been scored.

A status a person set through *Correct total (replace)* is recorded in `perf.status_override`
(m0009) and the rescore keeps it; the raw-entries screen marks it with a pencil. Results written
**before** that migration carry no marker, so the dry run lists any whose stored verdict it
cannot vouch for and leaves the call to you.

## Checking the screens

```bash
python tools/browser_check.py               # real headless Chromium against a throwaway app
python tools/render_fixture.py && node tools/render_check.mjs    # stub DOM, no browser, ~1s
```

Neither touches live data: both build their own data directory from the demo seed.
`browser_check.py` needs a Chromium — `python -m playwright install chromium`, or point
`MPCP_CHROMIUM` at an existing `chrome.exe`. Results are recorded in `docs/browser-checks.md`.

## Accounts

```bash
python tools/create_admin.py --username admin --password-stdin    # new master_admin, must change password
python tools/unlock_user.py <username>                              # clear a login lock
```

A master_admin can also clear locks in the admin panel ("Locked until" → Clear lock).

## Health

`GET /api/health` (master_admin): data directory, persistence check, migration version, per-table row
counts, schema diff, last backup age, key source (never the key), restore status.

## Hosted deployment (deferred)

The HuggingFace Space sync and data cutover (plan steps 0.8 and the HF cutover) are not done yet; they
wait for owner decision OD3. Do not push this branch or run the sync workflow until then.
