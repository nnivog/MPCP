# MPCP error codes

Every API error is an RFC 9457 `application/problem+json` body:
`type` (a link to the heading below), `title`, `status`, `detail` (the message shown in the UI, naming the actual values),
`instance` (the request id; quote it when reporting a problem), plus `code` and `details`.
`error` repeats `detail` for older UI code. The UI shows `detail` inline on forms, per row in import results,
and as a toast for background actions.

## bad_request
400. The request is missing a field or has an invalid value. The detail names the field and value.

## not_found
404. The route, department, item or backup does not exist.

## not_authenticated
401. Sign in required. The UI saves an unsent Quick Entry form, goes to the login page, then restores it.

## forbidden_capability
403. "Requires <capability> (<role>); ask your department admin". `details.capability`, `details.role`, `details.granted_by`.

## password_change_required
403. The account must change its password (security update). The UI redirects to `/change_password`.

## dept_required
400. A master_admin has no department selected. Select one with `POST /api/auth/switch_dept` (the UI opens the department picker).

## csrf_failed
403. The security token is missing or wrong. Reload the page and try again.

## locked_account
429. Too many failed sign-ins. The lock expires after 15 minutes; an administrator can clear it (admin panel, or `python tools/unlock_user.py <username>`).

## fy_locked
403. "FY <fy> is locked by <user>: <reason>". Ask a master_admin to unlock it (a reason is required).

## fy_not_found
404. The financial year profile does not exist.

## cp_closed
409. "This CP is closed". Closed CPs reject new submissions.

## cp_deleted
409. "This CP is deleted". Restore it first (dept_admin and above).

## cp_not_found
404. The CP ref or id does not exist.

## emp_not_found
404. The employee code or id does not exist or is deleted.

## not_owner
403. "You are not an owner of this CP", or you tried to enter results for someone else.

## not_linked
403. "Your account is not linked to an employee record; contact your department admin".

## duplicate_key
409. A result (or item id) already exists for that key. The detail names the existing row.

## duplicate_ref
409. "CP ref <ref> already exists; edit it, or Restore it if deleted". Also used for MP refs, usernames and department codes.

## duplicate_emp_code
409. The employee code already exists among active employees.

## date_fy_mismatch
400. The date's BS month/FY differs from the submitted FY/month. `details` gives both.

## date_out_of_range
400. The date is outside the supported calendar range (`details.supported_from` to `details.supported_to`). Never defaulted.

## invalid_date
400. The date is not in YYYY-MM-DD form.

## wf_bad_transition
409. The result is not in a state this step can be made from — approving something nobody has
taken for review, or submitting something already submitted. The body names the current state and
the states the step is legal from (`MPCP_WORKFLOW_POLICY.md` 3.1).

## wf_no_review_needed
409. Only a **non-compliant** result goes through review (OD-W2 b). This is read from the result's
current verdict, so it changes if a CP's tolerance or target is edited, or after
`tools/rescore.py --apply`: a result that becomes compliant leaves the review queue, and one that
becomes non-compliant joins it.

## wf_not_reviewer
403. A result is reviewed by its owner's manager (OD-W1 a), taken from `employees.manager_id` —
not by whoever holds `perf.review`. Someone with no manager is reviewed by the department heads.

## wf_not_approver
403. A department head approves, and **nobody approves their own result**. That second part is not
configurable.

## reason_required
400. Rejecting a result, or amending an approved one, needs a reason: it is what the owner reads
when the result comes back, and what the audit log keeps.

## evidence_type
400. Evidence is a short whitelist of extensions — a memo, a sheet, a picture of a signed form.
The body lists what is accepted. The list is short on purpose: a file a browser would render as a
document with script in it is a cross-site scripting hole in an internal tool, and the answer to
"why not just allow everything" is that evidence is handed back to other people.

## evidence_too_large
413. Evidence is capped at `MPCP_EVIDENCE_MAX_MB` (10 MB by default), and the size is counted
while the bytes are read rather than taken from the declared length, which is a claim by the
client. Nothing is left on disk when an upload is refused.

## tolerance_required
400. A checking point cannot be saved without a tolerance. There is no default and no fallback
anywhere in the code (scoring policy 3.2, OD-S1 c): a CP with no tolerance records results but
produces no score at all, so saving one would be saving a CP that silently reports nothing.
Enter `0` if the target itself is the threshold — that is a real answer, not a blank.

## direction_required
400. A checking point cannot be saved without saying whether a higher or a lower actual is
better (`higher_better`, `lower_better` or `range`). The score cannot be computed without it.
It used to be guessed from the unit string, which is the guess the scoring policy deleted.

## weights_invalid
400. The weights of every CP under one managing point must total 100 (scoring policy 3.4,
OD-S3 a). The message names the actual sum and lists each CP's weight. They are never rescaled
for you: silently turning 60/60 into 50/50 would move two people's figures without telling
anyone. Leave every CP under the MP blank for an equal split, or give them all a weight.

A **CP import** is refused whole when it would leave any managing point off 100 — including one
the file never mentions, which a CP moving away can unbalance. The body names each managing point
and what its CPs would have held. A weight is a rule about all the CPs under one managing point,
so half an import is not a usable state.

## override_requires_replace
400. A C/NC/NA status override can only be set through "Correct total (replace)", which needs perf.edit.

## idempotency_key_reused
422. The same `Idempotency-Key` was sent with a different body. Retries must resend the same body.

## audit_failed
500. The audit record could not be written, so the change was rolled back and nothing was changed.

## confirm_mismatch
400. The typed confirmation (`confirm`: the FY or department code) does not match.

## has_history
409. The item has performance history, so it can only be soft-deleted (or the department only deactivated).

## department_inactive
409. The target department is deactivated.

## busy
503. "The system is busy. Your entry was not saved. Retry". The UI retries once after 1 second.

## backup_failed
500. "Backup failed; nothing was deleted." `details.path` and `details.free_bytes`.

## backup_not_found
404. No backup with that id. Run `python tools/restore.py --list`.

## backup_invalid
400. The backup failed checksum or integrity verification.

## restore_rejected
400. A staged-restore file was rejected: not SQLite, larger than the limit (50 MB), or not matching the manifest checksum.

## app_running
409 (CLI exit 1). The app holds `DATA_DIR/.app.lock.db`. Stop the app, then re-run.

## server_error
500. "Something went wrong (ref: <request id>)". The exception is logged to stderr with the request id; it is never returned.

## file_too_large
413. The uploaded file has more data rows than `MPCP_IMPORT_MAX_ROWS` (default 200000). Nothing was imported.
Split the file, or export only the period you need. `details.limit`, `details.actual`, `details.env_var`.

## Startup and CLI codes

These are printed by `python app.py` and `tools/*.py` (exit 1) with the context and the fix.

- `config_missing_data_dir`: inside a container `MPCP_DATA_DIR` is required. Fix: `MPCP_DATA_DIR=/data`.
- `config_bad_backup_time`: `MPCP_BACKUP_DAILY_AT` is not a time. Fix: `HH:MM` in 24-hour local
  time, or empty to turn the scheduled backup off. It refuses to start rather than falling back
  to the default, because a typo would otherwise show up only as backups at the wrong hour.
- `no_admin`: no active master_admin. Fix: `python tools/create_admin.py --username admin --password-stdin`.
- `migration_failed`: names the migration, DB, SQL error, DBs already migrated, the pre-migration backup id and `DATA_DIR/logs/migrate-<ts>.log`.
- `duplicates_found`: names `DATA_DIR/reports/duplicates-<db>.csv`. Resolve per OD11, then `python tools/migrate.py --dry-run`.
- `migrate_lock_held`: another process is migrating. Stop it.
- `migrations_pending`: `MPCP_AUTO_MIGRATE=0` and migrations are pending. Run `python tools/migrate.py --apply`.
- `data_dir_not_empty`: `seed_demo.py` refuses a data directory that holds data.
- `wsgi_missing`: waitress is not installed, so there is no production server to serve with.
  Fix: `pip install --require-hashes -r requirements.lock`. It stops rather than falling back
  to Flask's development server, because a silent downgrade to it is defect N8 returning quietly.

## Dataset probe codes (DM-0)

Printed by `python tools/probe_dataset.py` (plan C.9). Exit 1 for these; exit 2 for a usage error;
exit 3 with `--strict` when rows would be rejected, and always for `structure_changed`.

- `file_type`: not an `.xlsx` saved by Excel, not UTF-8 CSV, or not a zip package. Fix: save as `.xlsx` or "CSV UTF-8".
- `file_too_large`: names which limit, the actual value, the limit and its env var (`MPCP_IMPORT_MAX_MB`,
  `MPCP_IMPORT_MAX_ROWS`, `MPCP_IMPORT_PART_MAX_MB`, `MPCP_IMPORT_MAX_RATIO`). Fix: export a table-only workbook or a CSV.
- `data_model_only`: the workbook keeps its data in the Excel Data Model, which MPCP cannot read.
  Fix: load the MPCP query to a worksheet table (`docs/powerquery/Report_STPL_GDR.m`) or export it as CSV.
- `table_not_found`, `sheet_not_found`, `choose_table`: list the tables and sheets found. Fix: pass `--table NAME`.
- `empty_file`: no header row.
- `dept_not_found`, `db_unreadable`: the `--dept` database does not exist or is not an MPCP department DB.
- `dependency_missing`: `defusedxml` is not installed. Fix: `pip install -r requirements.txt`.
- `structure_changed`: a C.0 column is missing; the output lists expected and found headers.

Rejected-row reason codes, each printed with its fix: `missing_key`, `company_not_allowed`, `cp_not_linked`,
`unknown_cp`, `unknown_emp`, `ambiguous_emp`, `not_owner_on_date`, `unknown_branch`, `unknown_sector`,
`invalid_status`, `missing_date`, `date_format`, `date_out_of_range`, `fy_locked`, `duplicate_key`
(the list and fix text live in `services/dataset_rules.py`).

## Dataset import codes (DM-3)

Returned by `/api/imports/*` and `/api/datasets/*` as problem+json (see `docs/datasets.md`).

- `structure_changed` (422): a standard column is missing; `details.missing`, `details.found`.
- `duplicate_key_in_file` (409): two rows share a record key; fix the file and upload again.
- `preview_stale` (409): something changed since the preview (`details.changed`); preview again.
- `batch_expired` (410): the 24 h preview expired; upload the file again.
- `batch_not_committable` (409): the batch is not previewed or awaiting review (`details.status_now`).
- `decisions_required` (409): a dataset admin must take a decision first (`details.decisions`).
- `import_running` (409, `Retry-After: 30`): another import is committing in this department; names who and when.
- `batch_undo_blocked` (409): a later import or edit changed the same records; undo that one first.
- `cp_already_linked` (409): the CP is fed by another active dataset (named).
- `key_change_not_allowed` (409): the record key of a dataset is fixed; create a new dataset code.
- `window_required` (422): this dataset takes its coverage window from the upload form.
- `repreview_not_supported` (409): only a dataset batch can be re-previewed; upload a master file again.
- `reconciliation_failed` (500): row outcomes did not add up; nothing was written. Report the request id.

## Derived results (DM-4)

- `dataset_fed_cp` (409): the CP is filled from a dataset (named). Correct the source report and refresh, or
  deactivate the dataset. Bulk and whole-FY deletes that would touch such results are refused as a whole.
- `confirm_mismatch` (400): FULL REPLACEMENT needs the typed text `<CODE> <from>..<to>` (`details.expected`).
- `reason_required` (400): this action records a reason in the audit log.
- `assignment_overlap` (409): back-dating would overlap another ownership of the same employee and CP.
- `dataset_inactive` (409): the CP is no longer fed by an active dataset.

## Master upload codes (DM-1)

- `undo_not_supported` (409): a batch that added sectors cannot be undone (no inactive flag for sectors).
- `batch_undo_blocked` (409): an item was edited after the batch, or an item it added is now in use.
- `decisions_required` (409): sensitive changes to items in use need a tick and a reason (`details.decisions`).
- `reason_required` (400): a sensitive-change tick needs a reason.
- `structure_changed` (422): the file has no key column for this master type.
