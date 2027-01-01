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

## The Windows desktop build

`dist\MPCP\MPCP.exe` is the same application in a window: same Flask routes, same
waitress server, same databases. It exists so a department can run MPCP without anyone
typing a command.

```bash
pip install -r requirements-desktop.txt
cp desktop_users.example.json desktop_users.json    # then set the initial passwords
python tools/build_windows.py --clean --package
```

**`desktop_users.json` holds the accounts the build ships with, and is gitignored.** A
password committed to a repository outlives the machine, the branch and the person who
chose it, so it is bundled into the exe and never into git; the build warns if the file is
absent and ships with no accounts. Every account in it is created with
`must_change_password=1`, so its password can do nothing but set a real one at first
sign-in — which is what allows a short, memorable starting password here where
`tools/create_admin.py` would refuse it.

That writes `dist/MPCP/` and a distributable `dist/MPCP-<date>-win64.zip` containing the
application, a `README.txt` and `Install-MPCP.ps1`, which creates Start Menu and Desktop
shortcuts and installs nothing.

| Where | What |
|---|---|
| `%LOCALAPPDATA%\MPCP\data` | databases, backups, evidence, logs — **this is what to back up** |
| `%LOCALAPPDATA%\MPCP\data\logs\desktop.log` | every message and traceback; a windowed build has no console, so this is the only place a failure appears |

The data directory is deliberately outside the application folder, so replacing the folder
with a newer build keeps every record. `MPCP_DATA_DIR` still overrides it.

**Three things the freeze has to be told**, all in `tools/build_windows.py`: the migrations
are found with `os.listdir` and then imported, so each ships as a data file *and* a hidden
import; `nepali_datetime` reads `calendar_bs.csv` at import, so its data is collected (without
it the BS calendar cannot be built and nothing works); and `index.html` is read at runtime
rather than imported. If a migration is ever added, the build picks it up automatically.

**Not signed.** Windows SmartScreen warns the first time on a machine that has not seen the
build before — *More info → Run anyway*. Signing needs a certificate, which is a purchase.

## Serving it in production

`python app.py` serves through **waitress**, a production WSGI server. It is not optional and
there is no fall back to Flask's built-in server: if waitress is missing, startup stops with
`wsgi_missing` and names the fix. Werkzeug's own documentation says its development server is
not for production, and it has no request-size limit and no slow-client protection (defect N8).

**One process, several threads — by design, not by limitation.** The app lock refuses a second
process, the daily-backup thread is correct only because of that lock, SQLite admits one writer,
and the migration runner asserts the rollback journal rather than WAL because a cross-file
transaction depends on it. A multi-worker server such as gunicorn would have to undo all four,
and would buy throughput a department of this size cannot use.

| Setting | Default | What it does |
|---|---|---|
| `MPCP_THREADS` | `8` | Size of the request thread pool. Raise it for more concurrent users, not for more throughput per user: one SQLite writer is still the limit. |
| `MPCP_HOST` | `127.0.0.1` | Set to `0.0.0.0` only when something else terminates TLS in front. |
| `MPCP_PORT` | `7860` | |

**Put a reverse proxy in front of it** — nginx, or IIS on a Windows host. TLS, the request-size
limit and any rate limiting belong there, not in the application. Keep `MPCP_HOST=127.0.0.1` so
nothing reaches the app except through the proxy.

**Dependencies install from a hashed lock.** `requirements.lock` pins every package, direct and
transitive, with the SHA-256 of every distribution published for that version, so the same lock
installs on Linux and on Windows:

```bash
pip install --require-hashes -r requirements.lock        # what the Dockerfile runs
pip install --require-hashes -r requirements-dev.lock    # adds pytest; what CI runs
```

`--require-hashes` refuses the whole file if any pin lacks a hash, so a substituted wheel stops
the install rather than reaching a deployment. After changing `requirements.txt`, regenerate the
lock with `tools/mklock.py` — the command is in the lock's own header — and the test suite fails
until you do.

## Backups

```bash
python tools/backup.py                 # manual backup
python tools/backup.py --list
```

Backups live in `DATA_DIR/backups/<id>/` with `manifest.json` (SHA-256 per file). 30 routine/manual
backups are kept; pre-migration, pre-restore, pre-delete and pre-rescore backups are pinned.

**A daily backup is taken automatically** at `MPCP_BACKUP_DAILY_AT` (local time, `02:00` by
default; set it empty to turn it off). It is an ordinary backup of kind `daily`, so it rotates
with the rest — 30 nights of history is the point, and a pinned daily would never be let go. The
schedule is keyed on the **date**, not on an interval, so an app that was off at 02:00 takes that
day's backup when it comes back, and takes only one. A failure is a line in the log and another
attempt the next day; it never stops the application. `/api/health` reports `last_backup` with its
age, which is the thing to watch.

A bad `MPCP_BACKUP_DAILY_AT` stops the app at startup rather than falling back to the default: a
typo would otherwise show up only as backups happening at the wrong hour.

**Still copy the backups folder off the machine regularly.** A scheduled backup on the same disk
protects against a bad migration or a wrong delete, not against losing the disk.

**Evidence is in the backup.** A backup also contains `evidence.zip` — the whole
`DATA_DIR/evidence/` tree in one archive, with its own SHA-256 in the manifest. A restore swaps
that tree in with the databases, all or nothing: if any part of the restore fails, the tree is
put back exactly as it was. A backup taken **before** this release carries no archive and leaves
the live tree alone, because it cannot speak about evidence and deleting files it never saw
would be the opposite of a restore.

## Evidence files

Evidence attached to a result is written to `DATA_DIR/evidence/<dept>/<result-id>/`, never into a
database and never into git. Each file is stored under a random name with a checked extension —
the name the person typed is kept in the database and shown back to them, but it never becomes a
path.

| Setting | Default | What it does |
|---|---|---|
| `MPCP_EVIDENCE_MAX_MB` | `10` | The largest single attachment. Counted while reading, not taken from the declared length. |
| `MPCP_RESTORE_MAX_MB` | `50` | Also the cap on the evidence archive in a staged restore. |

`DATA_DIR/evidence/` must be on the same persistent volume as the databases. If it is lost, the
rows remain and the screen reports each file as **missing** rather than pretending it is there.

**Disk.** Every backup carries a full copy of the evidence tree, and 30 backups are kept by
default, so the tree's size is multiplied by roughly that. PDFs and images barely compress. If
evidence grows, lower `MPCP_BACKUP_KEEP` rather than taking evidence out of the backup — a
restore that puts the databases back without the files they point at is not a restore.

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
