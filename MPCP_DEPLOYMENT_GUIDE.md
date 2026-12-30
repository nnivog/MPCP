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

## Accounts

```bash
python tools/create_admin.py --username admin --password-stdin    # new master_admin, must change password
python tools/unlock_user.py <username>                              # clear a login lock
```

A master_admin can also clear locks in the admin panel ("Locked until" → Clear lock).

## Health

`GET /api/health` (master_admin): data directory, persistence check, migration version, per-table row
counts, schema diff, last backup age, key source (never the key), restore status.

## Hosted deployment (HuggingFace Space)

`.github/workflows/sync_hf.yml` runs `sync_to_hf.py` on every push to `main`, and on demand from the
Actions tab. The script uploads **only git-tracked files**, so the databases, `secret.key`, backups and
the personal spreadsheets cannot reach the Space: they are untracked. Internal plans, the audit
documents, `tests/` and the CI files are left out too; `README.md` (the Space card) and `docs/errors.md`
(served at `/docs/errors.md`) are kept. Files already in the Space that are not in the upload set are
deleted, so the Space mirrors `main`.

Check what would be sent, without uploading anything:

```bash
python sync_to_hf.py --dry-run
```

Two settings are needed before the workflow can deploy. Until they exist it exits 2 with the reason and
nothing is pushed:

| Where | Name | Value |
|---|---|---|
| Repository **secret** | `HF_TOKEN` | A HuggingFace write token for the Space |
| Repository **variable** | `HF_SPACE_ID` | The Space repo id, `owner/name` |

The owner also sets these in the Space settings (OD3): persistent storage on, `MPCP_DATA_DIR=/data`,
`MPCP_SECURE_COOKIES=1`, `MPCP_COOKIE_SAMESITE=None`, `MPCP_TRUSTED_PROXIES=1` and `SECRET_KEY`.
After the first sync, confirm `GET /api/health` reports `persistent: true` with the row counts intact,
and sign in through both the `huggingface.co/spaces/...` page and the direct `*.hf.space` URL.
