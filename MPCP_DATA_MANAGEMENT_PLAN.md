<!-- /autoplan restore point: "D:\\ClaudeCode\\MPCP\\.gstack\\tmp\\autoplan\\fix-phase-0-1-autoplan-restore-20261114-140655.md" -->
# MPCP Data Management: Study and Implementation Plan

Status: **APPROVED by the owner on 2026-11-15** (gate reply `rec`: every recommendation accepted, OD-DM5 a, OD-DM14 a, OD-DM16 a, OD-DM18 a). Phase 2 started with DM-0 only; each later phase needs the owner's go-ahead. Original note: No source code, database, configuration or package was changed while preparing it. All database inspection used read-only SQLite connections (`mode=ro`); spreadsheets were read with openpyxl and zipfile without saving.
Date: 2026-11-14. Branch: `fix/phase-0-1` (MPCP 3.1, migrations master v3 / departments v4).

## Implementation plan

### A. Existing architecture assessment

**A.1 Application structure.** Flask 3.1.3 + SQLite, one process (`python app.py`, port 7860), one SQLite file per department (`data/logistics.db`, `data/salesmarketing.db`) plus `data/master.db`. Single-page UI in `index.html` (6,933 lines). `app.py` (5,186 lines, 119 routes) holds the routes. Shared logic lives in `services/`:
- `submission_service.write_result()`: the single performance write path. Checks capability, then link, CP, ownership and FY lock. `BEGIN IMMEDIATE`, upsert on `UNIQUE(emp_id, cp_id, period_key)`, modes add/replace/skip, idempotency keys.
- `permission_service`: capabilities plus a route `POLICY` table enforced in `before_request`.
- `audit_service.log_audit(conn=...)`: atomic audit through an attached `master` database.
- `assignment_service`: effective-dated `cp_assignments`/`mp_assignments`, reconciled from the legacy `cp_owners`/`mp_owners` in `after_request`. Also `mp_versions`/`cp_versions` snapshots and transfers.
- `calendar_service`: BS↔AD, FY starts 1 Shrawan, `period_key "<FY>/M<nn>"`.
- `database/runner.py`: migrations with per-DB `schema_migrations`, a pre-migration backup and a migration lock.
- `database/backup.py`: backups, rotation, verify, staged restore.

**A.2 Database structure (live data, read-only counts).**

| Table (department DB) | Rows | Business key today | Enforced? |
|---|---|---|---|
| `employees` | 38 | `emp_code` | yes, `ux_employees_code` (partial, active rows) |
| `mps` / `cps` | 2 / 5 | `ref` | yes, `ux_mps_ref` / `ux_cps_ref` (partial) |
| `locations` | 12 | `code` | yes, `UNIQUE` |
| `sectors` | 7 | `code` | **no** (no duplicates today) |
| `roles` (role templates) | 3 | `code` | **no** (no duplicates today) |
| `perf` | 1 | `(emp_id, cp_id, period_key)` | yes, `ux_perf_key` |
| `cp_assignments` / `mp_assignments` | 19 / 8 | `(item, emp, responsibility, valid_from)` | no |
| `emp_locations`, `emp_sectors`, `emp_roles`, `role_mps`, `role_cps`, `cp_owners`, `mp_owners` | small | composite PK | yes |
| `perf_cache` | 3 | `fy` (holds FY lock) | yes |

Master DB: `departments` (1, `code` UNIQUE), `users` (3, `username` UNIQUE), `masters` (24 rows, `UNIQUE(category, value)`; categories: `unit` 7, `frequency` 6, `cp_source` 4, `location_type` 4, `emp_level` 3), `audit_log` (149), `persons` (0), `tab_permissions`.

There is **no** Financial Year master table: an FY is derived from the Nepali calendar (`calendar_service`), and `perf_cache` holds the lock per FY. There is **no** Performance Category master and no Warehouse master. A warehouse is a `locations` row with `type='Warehouse'`. The Measurement Unit master is `masters.category='unit'`.

**A.3 Existing import/export paths (six imports, all writing directly to live tables).**

| Route | What it does | Problems found (static read of `app.py`) |
|---|---|---|
| `POST /api/employees/import` (`app.py:818`) | upsert on `emp_code` | Reads xlsx from **row 3**, so a template filled from row 2 silently loses its first record. Blank cells overwrite stored role/email. Unknown manager codes are silently ignored. No preview. Rows commit one by one with per-row exceptions swallowed, so a failure leaves a partial import. |
| `POST /api/mps/import_excel` (`:952`) | upsert on `ref`; replaces owners | No audit entry. Writes an `mp_versions` snapshot for **every** row, changed or not. Unknown owner codes are silently dropped. The code map includes deleted employees. |
| `POST /api/cps/import_excel` (`:1066`) | upsert on `ref`; replaces owners | All of the MP import's problems, plus: **an unknown `MP_Ref` silently sets `mp_id=''`, detaching an existing CP from its MP.** |
| `POST /api/mpcp/upload_excel` (`:2006`) | Creator parser, returns a preview tree | Preview only. Publish is a separate path. |
| `POST /api/perf/import` (`:2491`) | monthly CSV rows → `write_result(mode='skip')` | One transaction **per row**, so a failure mid-file leaves the file half imported. Existing keys are skipped and never refreshed. |
| `POST /api/perf/import_simple` (`:3037`) | dated rows → `write_result(mode='replace' or 'skip')` | Per-row transactions. Two rows for the same employee, CP and month **replace each other** (perf.edit holders) or the second is **rejected** (others). **Row-level (daily or document) data cannot be loaded correctly through any existing path.** |

Templates exist for employees, MPs, CPs and performance. `/api/perf/export` writes CSV without neutralising formula-leading cells.

**A.4 What the real performance source looks like.** `Master working for claude.xlsx` (14.9 MB) has one visible sheet, `Report Range`, which holds the `ReportRange` table with StartDate and EndDate. All data sits in the **Excel Data Model** (`xl/model/item.data`, 14.7 MB) and is fed by 29 Power Query queries. They read `Sql.Database` from the company NAV 2013 R2 SQL Server, for two companies (Sipradi Trading = STPL, Sipradi Autoparts = SAP). The report queries, which are the performance datasets:

| Query | Base NAV table | Period date (window filter) | Per-row compliance columns computed in Power Query |
|---|---|---|---|
| `Report_Custom_Clearace` | `$Vehicle` ⋈ `$CC Memo Line` on VIN | `PP Date` | `CC Compliance` (≤3 days), `Registration Compliance` (≤15, "C with Reg Pending"), `BOE Dispatch Compliance` (≤45) |
| `Report_STPL_GDR`, `Report_STPL_GDR_Basic` | STPL `$Good Dispatch Register` | `Posted Invoice_ Shipment Date` | `Dispatch_Compliance` ("C Pending Dispatch", …), `Receipt_Compliance` ("C In Transit", …) |
| `Report_SAP_GDR` | SAP `$Good Dispatch Register` | `Posted Invoice_ Shipment Date` | same pattern, different thresholds |
| `Report_Sahamati_Line` | `$Sahamati - Namsari Line` (type Sahamati) | `Sahamati Requested Date` | `Sahamati Compliance`, `Document Sent Compliance`, `Registration From Receipt Compliance` |
| `Report_Namsari Line` | same table (type Namsari) | `Sahamati Memo.Requested Date` | `Namsari Compliance` ("C in Process", …) |
| `Report_Vehilce Dispatch Header` | `$Vehicle Dispatch Header` | `Dispatch DateTime` | `Demo_Status` ("Violated Demo", …) |
| `Report_Vehicle Stock` | `$Vehicle` ⋈ `$Item Ledger Entry` | none (snapshot, "Ageing Today") | none |

Consequences for the design:
1. **openpyxl cannot read the Data Model, and a Python server cannot run Power Query.** MPCP can only read rows that Excel has loaded into a worksheet table, or that were exported to CSV. The workbook as it is today gives MPCP zero rows.
2. Every file is a **window** (StartDate–EndDate). A record missing from a May file is not "deleted" if its date is in April. Missing-record logic must be scoped to the file's coverage window.
3. Compliance values change between refreshes. They depend on `DateTime.LocalNow()`: a "C In Transit" row becomes C or NC later. The same record must be **updated**, which is why UPSERT is required.
4. Document numbers are per company, so **every key includes the company**.
5. The queries drop NAV's `timestamp` (rowversion) and `Last Date Modified`, so no reliable change indicator reaches the file today.
6. GDR rows carry `Driver_s Mobile No_` (personal data). MPCP should store only the mapped columns.

**A.5 Dashboards and calculations.** Every dashboard, report and analytics route reads `perf` (`total`, `compliant`, `pct_compliant`, `status`, `period_key`, `emp_id`/`emp_code`, `cp_id`/`cp_ref`, `mp_ref`). They do not care how a `perf` row was produced. Any new data must therefore land in `perf` with exactly today's shape and through the same upsert code `write_result` uses, so that dashboards and calculations stay unchanged.

**A.6 Limitations and risks.**
- R1. There is no staging. Every import writes live tables directly.
- R2. There is no file-level atomicity (per-row commits).
- R3. There is no preview, except in the Creator.
- R4. There is no import history beyond one audit line per batch (none at all for MP/CP imports).
- R5. Silent data loss in existing imports: the row-3 start, the blank-overwrite, and the MP detach.
- R6. `sectors.code` and `roles.code` are not unique.
- R7. Row-level data has nowhere to live (`perf` is monthly aggregates).
- R8. The real source format (Data Model) is unreadable by the server.
- R9. Untrusted xlsx parsing: there is no row/size budget, and openpyxl XML parsing is not hardened.

### B. Master data import design

**B.1 Master types (actual, from the schema).** No new master types are invented. FY stays derived from the calendar, so it is not uploadable. A "Warehouse master" is the Location master filtered by type.

| Master | Scope / DB | Unique business key | Required fields | References validated | Who may import |
|---|---|---|---|---|---|
| Departments | master.db | `code` | code, name | — | master_admin |
| Lookup masters (unit, frequency, cp_source, location_type, emp_level) | master.db | `(category, value)` | category, value | category ∈ known set | master_admin |
| Employees | dept DB | `emp_code` | emp_code, name | manager_code → employees; level → `emp_level` | dept_admin |
| Locations (incl. warehouses) | dept DB | `code` | code, name, type | type → `location_type` | dept_admin |
| Sectors | dept DB | `code` (new unique index) | code, name | — | dept_admin |
| Role templates | dept DB | `code` (new unique index) | code, name | — | dept_admin |
| Managing Points | dept DB | `ref` | ref, title | freq → `frequency` | dept_admin |
| Checking Points | dept DB | `ref` | ref, title, mp_ref | mp_ref → active MP (**reject if unknown**); freq; source → `cp_source` | dept_admin |
| CP/MP ownership | dept DB | `(item_ref, emp_code, responsibility)` open assignment | item_ref, emp_code | both exist and are active | dept_admin |
| Employee ↔ location / sector / role links | dept DB | `(emp_code, loc_code)` etc. | both codes | both exist | dept_admin |

User accounts are **not** bulk-imported, because credentials must not travel in spreadsheets. An employee upload can carry an optional `username`, which only **links** an existing user to the employee (`users.employee_id`).

**B.2 Insert and update rules (upsert by business key).**
1. Keys are trimmed and compared case-insensitively. They are stored as entered on insert and never rewritten on update.
2. A key that is not in the DB is **new**. A key that is in the DB with every mapped field equal is **unchanged** and not written: no version snapshot, no audit row. A key with a field difference is **updated**, and the preview shows the old → new value of each changed field.
3. **A blank cell means "keep the stored value", never "erase".** To clear an optional field the cell holds `#CLEAR`.
4. A key that matches only a **soft-deleted** row is rejected ("deleted, restore first"). Import never revives a deleted record implicitly.
5. Import never deletes. A master missing from the file is untouched. Deactivation is an explicit column (`status=inactive` for MPs/CPs, `active=0` for locations and lookups) and goes through the same protection rule as B.3.
6. Ownership columns (`Owner_Codes`) are **additive by default**. Owners in the file are added; existing owners not in the file stay. "Replace owners" is a separate, explicit option.
   - Ownership changes are written to the legacy owner tables (`cp_owners`/`mp_owners`), the same path the UI uses. The batch then calls `assignment_service.reconcile(conn)` inside its own transaction, so the `after_request` reconcile finds nothing to change and never reverts the import.
   - Removed owners are closed with `valid_to=yesterday`, as `reconcile` already does.
   - An optional `Valid_From` column back-dates an assignment the batch newly opens. This is allowed only to a date with no overlapping owner, and is audited, so back-filled dataset months can be attributed.
   - An optional `Primary` (Y/N) column sets `is_primary`. The same is available as an audited single action, `POST /api/cps/<id>/primary_owner` (`assign.manage`, DM-2).
7. MP and CP updates write one `mp_versions`/`cp_versions` snapshot per **changed** item, with `reason='import <batch_id>'`.

**B.3 Protection of referenced masters.** "Referenced" means used by `perf` rows (the same queries `_KINDS` uses for soft delete) or by dataset records (section C).
- Key changes are impossible by construction, because the key identifies the row.
- **Sensitive changes** to a referenced item need a ticked confirmation and a reason in the preview, and are recorded in the version history:
  - re-parenting a CP to a different MP;
  - changing a CP's or MP's `target` or `unit`;
  - deactivating an item;
  - moving an employee to another manager.
- Rows with sensitive changes are listed separately, and the commit is refused until each is acknowledged.
- Deleting a referenced item through import is impossible. Soft delete stays a UI action with its existing rules.

**B.4 Validation rules (all masters).**
- Required fields are present.
- Types are checked: integer level, known frequency.
- Lookup values exist in `masters`.
- References resolve to active rows, either in the DB or earlier in the same file (a CP may reference an MP created in the same upload).
- A key may appear **only once per file**. Duplicates are rejected with every row number listed.
- Unknown columns produce a warning. A missing required column rejects the whole file before any row is classified.

### C. Performance data import design

**C.1 Two layers, one write path.**
- **Layer 1, dataset records (new):** each source row is stored once per record key as a `ds_records` row. Only the mapped columns are kept, together with its event date, period, company, location, CP link and compliance value.
- **Layer 2, monthly results (existing `perf`):** for each CP fed by a dataset, MPCP derives `total` (counted records) and `compliant` (records classified C) per `(employee, CP, period)`. It writes them through `_upsert_perf(conn, ...)`, a transaction-free helper extracted from the body of `write_result()`. `write_result()` keeps calling the same helper inside its own `BEGIN IMMEDIATE`, so its behaviour does not change. Derivation calls the helper inside the batch transaction. Calling `write_result()` per row would not work: `core.immediate` commits any pending transaction first (`database/core.py:43`), which would break batch atomicity.
- Derivation recomputes and sets the row; it is never additive. It runs as a system actor recorded with the batch id and the committing user. It skips per-user ownership checks, but enforces the CP-not-deleted (C.10 E10) and FY-lock checks. It sets status by the OD-DM5 rule, not `calc_status`. Dashboards keep reading `perf` unchanged.
- `perf` gains one nullable column, `source` (`manual` | `import` | `dataset:<code>`). Existing rows get NULL, meaning legacy. No existing value is rewritten.
- **Counting rules:**
  - `total` = records classified C + NC, and `compliant` = C.
  - `pending` and `excluded` records are not counted, but they are shown in drill-through.
  - No derived row is created for a key with no counted records.
  - When an existing derived row drops to zero counted records, it is removed (OD-DM13). It is derived data: the removal is audited, and its before-image is kept in `import_batch_rows`, so Undo restores it.
  - A zero row cannot be kept: several dashboard queries count rows (`COUNT(*)`, `app.py:3462`, `:4205`), so a kept zero row would lower their percentages.
  - A manual row is never touched.

**C.0 Standard performance upload format (owner decision, 14 Nov 2026).** Every performance report is changed in Power Query to deliver the same columns, one row per document (line) per CP. MPCP therefore does not map columns, classify labels or work out the employee, branch or sector. It **validates** what the report says. Where C.2, C.3, C.8 or any other section describes mapping, classification maps or attribution rules, this section replaces it.

| Column | Required | Meaning | MPCP check (failure rejects that row, with the reason) |
|---|---|---|---|
| `Company` | yes | STPL or SAP | must be one of the dataset's allowed companies |
| `Doc_No` | yes | source document number (GDR No_, VIN, Document No_, dispatch No_) | not blank |
| `Doc_Line` | when the source is line-level | line number, or a second identifier such as VIN | not blank when the dataset's key includes it |
| `CP_Ref` | yes | the Checking Point this row measures | a CP linked to this dataset and not deleted; a CP closed today is a warning (C.10 E10) |
| `Emp_Code` | yes | the employee accountable for this row | an employee of this department (current or former) who owned `CP_Ref` on `Event_Date` according to `cp_assignments` (OD-DM18); inactive today is a warning (C.10 E10) |
| `Event_Date` | yes | the date that sets the month: the date the query filters its window on | a valid date, inside BS 1975–2100; its FY is not locked |
| `Branch_Code` | yes | branch | exists in Locations (`locations.code`) |
| `Sector_Code` | yes | segment | exists in Sectors (`sectors.code`) |
| `Status` | yes | `C`, `NC`, `PENDING` or `EXCLUDED` (case-insensitive) | any other value rejects the row with the value named; MPCP never guesses |
| `Raw_Status` | optional | the report's own label, for example "C In Transit" | shown in drill-through only |
| `FY` | optional | the report's fiscal year | cross-check only: a mismatch with MPCP's calendar is a warning |
| `Window_From`, `Window_To` | optional | the report's StartDate / EndDate, the same on every row | used as the coverage window; otherwise the `ReportRange` table, otherwise entered at upload |
| any other column | optional | kept for drill-through only if listed in the dataset's "keep" list | all others are dropped (for example drivers' mobile numbers) |

Rules that follow from this format:
- **Record key** = `Company + Doc_No (+ Doc_Line) + CP_Ref`.
  - A document line measured against two CPs is two rows: Power Query unpivots the compliance columns, and MPCP supplies that M step.
  - Re-sorting or re-uploading the file never changes a row's identity.
- **Results:**
  - `perf` is derived per (`Emp_Code`, `CP_Ref`, month): `total` = rows with Status C or NC, `compliant` = rows with Status C.
  - `PENDING` and `EXCLUDED` rows are stored and shown, but not counted.
- **Warnings only** (the row still counts):
  - the employee is not linked in MPCP to that `Branch_Code` or `Sector_Code`;
  - the `FY` column disagrees with MPCP's calendar.
- **Standard header check:**
  - A file missing a required column fails as `structure_changed`, listing the missing columns.
  - Extra columns are ignored unless kept.
- Primary owners are no longer needed for attribution. The owner-on-date check still needs correct assignment dates, so the ownership import keeps `Valid_From` (B.2 rule 6).
- What MPCP still does itself:
  - fiscal year, month and quarter from `Event_Date` with its own calendar;
  - duplicate, window, missing and reactivation handling;
  - the FY lock, manual-row conflicts and the dataset-fed guard;
  - history and undo.

**C.2 Dataset definitions (simplified by C.0).** A dataset is one report. Its definition is versioned, and the key choice cannot change between versions; a new key means a new dataset code. It holds:
- `code`, `name`, the allowed `Company` values and `source_system` (for example "NAV 2013 R2 / Power Query Report_STPL_GDR, 2026-11");
- the CPs it may feed. A CP is linked to at most one active dataset (`cp_already_linked`); deactivating a dataset releases its CPs;
- the document key: `Doc_No` or `Doc_No + Doc_Line`;
- the window source: the `Window_From`/`Window_To` columns, the `ReportRange` table, or entered at upload;
- the extra columns to keep for drill-through.

**C.3 What each report puts in the standard columns** (from the current Power Query logic; confirmed by the probe on the first real file):

| Report (query) | `Doc_No` | `Doc_Line` | `Event_Date` | Rows per document |
|---|---|---|---|---|
| STPL GDR / SAP GDR | GDR No_ | Line No_ | Posted Invoice_ Shipment Date | one per CP: dispatch and receipt |
| Custom Clearance | VIN | — | PP Date | one per CP: CC, registration, BOE dispatch |
| Sahamati / Namsari | Document No_ | VIN | Sahamati Requested Date / Sahamati Memo.Requested Date | one per CP |
| Vehicle Dispatch | No_ (dispatch header) | — | Dispatch DateTime | one per CP |
| Vehicle Stock | not in this plan (snapshot data, no CP) | | | |

No key ever uses a row number, a sheet position or the upload time. `row_hash` covers the non-key columns (Status, Emp_Code, Branch_Code, Sector_Code, Event_Date, Raw_Status and the kept columns), so a change to any of them counts as an update.

**C.4 Import modes.**

| Mode | Behaviour | Who | Default |
|---|---|---|---|
| UPSERT / REFRESH | New key → insert. Same key with a different `row_hash` → update (the old version goes to `ds_record_history`). Same hash → unchanged, no write. Never duplicates. | `perf.import` (dept_head+) | **Yes** |
| INSERT ONLY | New keys inserted. Existing keys reported as `rejected: exists`. | `perf.import` | |
| FULL REPLACEMENT (scoped) | Scope = dataset + coverage window (dates). Records in scope that are absent from the file are **deactivated** (soft, `deactivated_at`/`by`/`reason`), never deleted. The file's records are upserted. Requires: a pinned `pre-delete` backup, a typed confirmation of the dataset code and window, and a reason. | `perf.delete` (dept_admin) | |
| INCREMENTAL | Process only rows whose change indicator moved. **Not offered now:** the files carry no reliable change indicator (A.4.5). UPSERT with `row_hash` already skips unchanged rows. Enable later if the queries keep NAV `timestamp`. | — | deferred |

**C.5 Records missing from the latest file.**
- After an UPSERT, every active record of the dataset whose `event_date` lies **inside the file's coverage window** and whose key is absent from the file is flagged `missing_since=<batch>`. Records outside the window are not touched.
- The coverage window comes from the `Window_From`/`Window_To` columns when present, otherwise from the workbook's `ReportRange` table, otherwise it is entered at upload. It is shown in the preview.
- A flagged record **stays active and counted**. It is listed on a "Missing from source" review screen.
- A dept_admin can then deactivate selected records, with a reason, in one audited operation that recomputes the affected `perf` rows.
- A record that reappears in a later file clears its flag automatically.
- Nothing is ever deleted automatically. The counting policy for flagged rows is decision OD-DM6.

**C.6 Validation before import.** Checks:
- the C.0 columns present (header compared with the standard; a renamed or missing column fails the file as `structure_changed`, with an expected/found diff);
- **file limits** (configurable):
  - the parts actually read (worksheets, sharedStrings, tables) ≤ 20 MB compressed in total (`MPCP_IMPORT_MAX_MB`); the whole upload ≤ the existing request cap (`MAX_CONTENT_LENGTH`, 55 MB). A 15 MB Data Model inside the workbook therefore does not cause a rejection. DM-0 still recommends a separate table-only workbook or CSV per query, and the probe reports the file and part sizes;
  - ≤ 200,000 data rows;
  - each worksheet or sharedStrings part ≤ 100 MB uncompressed, with a compression ratio ≤ 100;
  - parts under `xl/model/` and `customXml/` (Data Model, Power Query) are never read and do not count toward the limits;
  - tables are resolved by name by parsing `xl/tables/*.xml` (table name → sheet and cell range), because openpyxl's read-only worksheets expose no tables. The range is then streamed with `read_only=True, data_only=True`. `ReportRange` is read the same way;
- `Event_Date` must be the date the source query filters its window on (C.3), otherwise window-scoped missing detection is wrong. The preview warns about records dated outside the window;
- `ReportRange` cells are read as cached values (`data_only=True`). A cell with no cached value means the window must be entered by hand;
- dates parse (Excel date cells or ISO `YYYY-MM-DD` text, C.10 E12; the NAV `1753-01-01` sentinel counts as empty);
- numbers parse;
- the CP ref exists, is linked to this dataset and is not deleted (C.10 E10);
- the event date maps to an FY inside the supported calendar range (BS 1975–2100);
- the FY is not locked;
- duplicate keys within the file;
- keys that match a **deactivated** record (deactivated by undo, by missing-record deactivation or by FULL REPLACEMENT) get the preview outcome `reactivated`, with the original deactivation reason. They are reactivated only after an explicit tick by a `datasets.manage` holder; otherwise they are skipped;
- `Status` must be C, NC, PENDING or EXCLUDED (C.0); any other value rejects that row with the value named, so MPCP never guesses a status. `Emp_Code`, `CP_Ref`, `Branch_Code` and `Sector_Code` are validated as in C.8.

**Commit rules.**
- **Changes to reviewed months** (OD-DM14). Compliance values depend on refresh time (A.4.3), so a refresh can move an old month. The preview lists every derived (emp, CP, month) whose values would change in a month older than the previous month ("this batch changes N already-reviewed months"). Committing those changes needs an explicit tick by a `datasets.manage` holder; otherwise those months keep their current values and the records stay pending re-derivation.
- Rows rejected in the preview are skipped, and the commit proceeds for the rest.
- Duplicate keys within the file block the commit.
- **Stale-preview re-check:**
  - Inside the commit transaction every row is classified again against the current DB.
  - If any row's outcome differs from the stored preview, the commit aborts with `preview_stale`, writes nothing, and the user re-previews.
  - This covers masters and datasets alike, including edits made through other screens since the preview.
- **Lifecycle:**
  - Every upload (manual or source) is parsed on arrival. MPCP keeps `data/imports/<batch>/source.mapped.csv` (mapped columns only) and the original file's SHA-256, then deletes the original.
  - A previewed batch that is not committed within 24 h becomes `expired`, and its CSV is deleted (its row outcomes stay).
  - The mapped CSVs of the last 5 committed batches per dataset, master type or source are kept (OD-DM12). They can be re-imported with the same definition.

**Legacy routes after wrapping** (single request: preview and commit happen in one call and one transaction, as today's routes behave). The write checks of `write_result` (capability, link, CP, ownership, FY lock) are extracted into `check_write(db, user, ...)`, which both `write_result` and the batch path call.

| Route | Duplicate keys in file | Semantics kept from today | Outcome names (`_import_summary`) |
|---|---|---|---|
| `employees/import`, `mps/import_excel`, `cps/import_excel` | both rows rejected; the rest commits | upsert on the key; R5 fixes apply (blank keeps the value, unknown MP_Ref rejected, unknown owner codes rejected) | new→added, updated→replaced, unchanged→skipped (`unchanged`), rejected/duplicate→rejected |
| `perf/import` | today's per-row rule | mode `skip`: an existing (emp, CP, month) is skipped | added, skipped (`exists`), rejected |
| `perf/import_simple` | today's per-row rule: for `perf.edit` holders the last row of a month wins (`replaced`, audited as `PERF_REPLACE` in the same transaction); for others the second row is rejected | modes `replace`/`skip` as today | added, replaced, rejected |

In DM-1 only atomicity and batch history are new for these routes. DM-4 adds the dataset-fed guard and stamps `source='import'` on the rows they write, once `m0006`/`m0007` exist.

**C.7 Historical protection.**
- Records are never deleted.
- An update keeps the before-image in `ds_record_history`.
- A locked FY rejects any record whose period falls in it (the same `fy_locked` error as today).
- Derived `perf` rows are only (re)computed for periods touched by the batch.
- A **manual** `perf` row (source manual/import/NULL) is **never overwritten** by derivation. If a derived key collides with a manual row, that period/CP/employee is reported as a conflict for a dept_admin to resolve.
- **One guard for dataset-fed CPs** (OD-DM7): `assert_not_dataset_fed(db, cp_id, row=None)`.
  - It runs in `_upsert_perf` (skipped only for derivation), in `PUT`/`DELETE /api/perf/<pid>`, in `/api/perf/bulk_delete` and in `_whole_fy_delete` (`/api/perf/bulk_delete_fy`, `POST /api/cache/<fy>/clear`, `DELETE /api/cache/<fy>`; C.10 E18).
  - It rejects any non-derivation write to a CP linked to an active dataset, and any edit or delete of a row whose `source` is `dataset:*`, with "This CP is filled from dataset X" (`dataset_fed_cp`).
  - This covers Quick Entry, `POST /api/perf`, both legacy perf imports and hand edits, so a later refresh cannot silently erase hand-entered values.
  - The guard applies only to CPs linked to an **active** dataset. Deactivating a dataset releases its CPs; its `dataset:*` rows stay as they are and become editable under the normal rules.
- **Conflict resolution** (`datasets.manage`, audited, before-image kept in the batch). A manual-row conflict is listed until resolved with one of two actions:
  - **Keep manual**: the manual row stays, and the derived values for that key are dropped from this and later batches until released.
  - **Replace with derived**: the manual row is overwritten with the derived values and `source` becomes `dataset:<code>`.
  - Only this action bypasses the guard.
- **Hand-over between datasets**: derivation adopts a `dataset:*` row on a CP that its dataset now feeds, for example when a new dataset code replaces an old one, but only while the row is unedited (C.10 E15).

**C.8 Reference mapping: employee, branch, sector and fiscal year.** Owner decision (14 Nov 2026): the report supplies these columns (C.0). MPCP validates them; it does not derive them.

| MPCP field | Column | MPCP check | On failure |
|---|---|---|---|
| Employee | `Emp_Code` | an employee of the department (current or former) who owned `CP_Ref` on `Event_Date` (C.10 E10) | row rejected with the reason (OD-DM18); inactive today is a warning |
| Checking Point | `CP_Ref` | a CP linked to this dataset and not deleted | row rejected; closed today is a warning |
| Branch | `Branch_Code` | exists in Locations | row rejected; the probe lists unknown codes |
| Sector (segment) | `Sector_Code` | exists in Sectors | row rejected |
| Fiscal year, month, quarter | `Event_Date` (`FY` optional) | `calendar_service`: AD → BS, FY from 1 Shrawan, `period_key`; an `FY` column is only cross-checked | a blank or out-of-range date, or a locked FY, rejects the row; an FY mismatch is a warning |
| (warning only) | `Emp_Code` + `Branch_Code`/`Sector_Code` | the employee is linked to that branch and sector in MPCP | preview warning; the row still counts |

- Each record stores `emp_id`, `cp_id`, `location_code`, `sector_code`, `fy` and `period_key`.
- Monthly results stay per (employee, CP, month), as today.
- For dataset-fed CPs, a record-weighted **by-branch / by-sector view** reads `ds_records`.
- The probe (T27) reports every value MPCP would reject, so the report can be fixed before the first import.
- **Existing dashboard defects found while checking this.** They are outside this plan's scope, and fixing them changes existing calculations, so they need the owner's approval (OD-DM16):
  1. `/api/analytics/by_location` selects `p.loc`, a column `perf` does not have. The SQL error is swallowed, so **By Location always returns empty** (`app.py:3241-3262`; verified read-only: "no such column: p.loc").
  2. `/api/analytics/by_sector` groups by the free-text `employees.dept` (values today: Logistics, Customs, VDoTM, Ops), not by the Sectors master (`app.py:3278-3290`).

**C.9 Interfaces, errors and CLI contract (DX review).** Where other sections differ, this section wins.

**Probe (DM-0, runs before any dataset table exists).**
- Command: `python tools/probe_dataset.py FILE [--sheet S | --table T] --definition docs/datasets/stpl_gdr.json --dept logistics [--strict] [--json]`.
  - The definition can be given inline instead: `--key Doc_No+Doc_Line --companies STPL --cps LM-GDR-1,LM-GDR-2`.
  - `--sheet` and `--table` are optional for CSV.
  - `--dept` opens that department DB **read-only** (`mode=ro`) to resolve employees, owners on date, branches and sectors.
- Output: row count, duplicate keys with row numbers, min/max `Event_Date`, every rejected value per reason code with counts, and the owner-on-date failures with the earliest `Event_Date` per (`Emp_Code`, `CP_Ref`).
  - `--json` prints `{"rows":N,"duplicates":[{"key":…,"rows":[…]}],"rejects":{"<reason_code>":{"<value>":count}},"owner_gaps":[{"emp":…,"cp":…,"earliest":…}]}`.
- Exit codes:
  - 0: clean;
  - 3: duplicates or rejects found, with `--strict`. This is the DM-0 gate;
  - 1: operational failure (file unreadable, limits exceeded);
  - 2: usage error.
- Shipped with DM-0:
  - `docs/datasets/stpl_gdr.json`: a sample definition;
  - `docs/powerquery/Report_STPL_GDR.m`: copy-paste M steps that add the C.0 columns and unpivot to one row per CP.

  The Data Model-only message, `structure_changed` and the Expected columns download all link to them.

**CLI invocation style.** All tools are run as `python tools/<name>.py`, like the existing tools. No `python -m`.

**`tools/import_file.py`** (DM-3, taste decision 26): `python tools/import_file.py FILE --dataset CODE --mode upsert [--commit-if-clean] --yes --json`. It runs the same engine as the UI, for DM-0 trials, tests and recovery. "Clean" has one definition, C.10 E11. Unlike `migrate.py` and `restore.py`, this tool and `refresh_source.py` run while the app is running (C.10 E3).

It uses the same exit codes as `refresh_source`.

**`tools/refresh_source.py` exit codes** (DM-6; this fixes a CAP4 finding: a refresh that imports nothing must not report success):

| Status | Exit code |
|---|---|
| `ok`, `no_change` | 0 |
| `failed`, `unavailable` | 1 |
| usage error | 2 |
| `needs_review` | 3 |

Every run prints `--json` `{status, reason_code, batch_id, counts, fix}` on stdout and the reason on stderr, so Task Scheduler never shows "success" for an import that did not happen.

**Status enums (one place).**
- `import_batches.status`: `previewed`, `awaiting_review`, `committing`, `committed`, `failed`, `expired`, `rolled_back`.
- `ext_sources.last_status`: `ok`, `no_change`, `needs_review`, `failed`, `unavailable`, with the reason in a separate `last_reason_code` (for example `source_locked`, `structure_changed`, `access_denied`, `not_found`, `network_path`).
- Row outcomes: F.7 item 13.

**Kind slugs (path and body alike):** `employees`, `locations`, `sectors`, `roles`, `mps`, `cps`, `ownership`, `emp_links`, `departments`, `lookups`, `dataset/<code>`. `import_batches.kind` stores the same slug.

**Pagination.** Every row list (preview rows, `GET /api/imports/<batch>`, rejected rows, missing records, drill-through) takes `?page=&per_page=100&outcome=&q=`. `per_page` is at most 500.

**Rejected-row reason codes.**
- The codes, each with a fix:
  - `missing_key`: fill `Doc_No` / `Doc_Line`;
  - `company_not_allowed`;
  - `cp_not_linked`: link the CP in Dataset Setup or correct `CP_Ref`;
  - `unknown_emp`;
  - `not_owner_on_date`: correct `Emp_Code`, or back-date the ownership with the route below;
  - `unknown_branch`, `unknown_sector`: add the code in Locations / Sectors, or correct the report;
  - `invalid_status`;
  - `date_out_of_range`;
  - `fy_locked`: ask a master_admin to unlock the FY, or drop the rows;
  - `duplicate_key`.
- The rejected-rows CSV has columns `row_no, record_key, reason_code, value, fix`. It contains only C.0 columns and kept columns.
- `before_json` and `after_json` likewise hold only stored columns, so unkept columns such as phone numbers never reach logs.

**New error codes** (added to `docs/errors.md` with their fix text; every problem+json body carries `instance` = request id):

| Code | When | Fix / recovery | Side effects |
|---|---|---|---|
| `invalid_status` | a row's Status is not C/NC/PENDING/EXCLUDED | correct the report | none (row skipped) |
| `batch_expired` | commit after the 24 h preview TTL | re-upload the file (its CSV was deleted) | none |
| `batch_not_committable` | commit of a batch in a status other than `previewed` or `awaiting_review` (names the status) | open the batch from Import History | none |
| `decisions_required` | Confirm while decisions are open (lists the decision keys) | tick them, or Send for review | none |
| `reconciliation_failed` | derived totals disagree inside the commit (`details`: key, counted, perf.total) | report it with the request id; nothing was written | none (rolled back; the batch is then marked `failed` in a separate write) |
| `import_running` | a write, or a second commit of the same batch, during a commit in that department, from the app or a CLI process (C.10 E3, E4) | wait; `Retry-After: 30`; links the batch | none; the Quick Entry form is kept, as in the existing 401 flow |
| `source_locked` | the file is still being written after 3 retries | retry after Excel finishes saving | none |
| `source_unavailable` | not found, access denied or network path | per class, for example "grant read on `\\server\share` to `<process account>`" (names the actual process identity) | none |
| `source_outside_roots` | the path is not under `MPCP_SOURCE_ROOTS` | shows the resolved path and, to master_admin, the configured roots; roots are changed in server config and need a restart | none |
| `file_too_large` | any limit (names which limit, the actual value, the limit and its env var) | export a table-only workbook or CSV | none |
| `backup_failed` | the pre-delete backup fails before FULL REPLACEMENT | free disk space and retry | none |
| `confirm_mismatch` (existing) | the typed confirmation does not match | retype `<CODE> <from>..<to>` | none |

- `unknown_compliance_value` is dropped (C.0 removed classification).
- `dataset_fed_cp` adds its fix: "correct the source report and refresh, or deactivate dataset X".
- `cp_already_linked` names the other dataset.
- Commit is idempotent: committing an already-committed batch returns its stored result. A commit runs in one transaction, so its side effects are all or nothing.
- Unexpected exceptions keep today's behaviour (traceback with request id on stderr, `app.py:346`), and `import_batches.error` stores the request id.

**Configurable limits** (`config.py`, documented defaults):
- `MPCP_IMPORT_MAX_MB` = 20;
- `MPCP_IMPORT_MAX_ROWS` = 200000;
- `MPCP_IMPORT_PART_MAX_MB` = 100;
- `MPCP_IMPORT_MAX_RATIO` = 100;
- `MPCP_PREVIEW_TTL_HOURS` = 24;
- `MPCP_REVIEW_PAUSE_DAYS` = 7;
- `MPCP_IMPORT_KEEP_BATCHES` = 5;
- `MPCP_SOURCE_LOCK_RETRIES` = 3;
- `MPCP_SOURCE_STABLE_SECONDS` = 2;
- `MPCP_REVIEWED_MONTH_LAG` = 1 (months; older months need the OD-DM14 tick; the default for datasets without `reviewed_month_lag`, C.10 E14);
- `MPCP_COMMIT_STALE_MINUTES` = 15;
- `MPCP_DROP_REVIEW_PCT` = 20;
- `MPCP_IMPORT_CACHE_MB` = 256;
- `MPCP_IMPORT_PARSE_SLOTS` = 2.

**Per-dataset owner check.** A definition field `owner_check: reject | warn` (default `reject`, OD-DM18). Choosing the documented alternative needs no code change.

**Operator docs:**
- `docs/datasets.md`: standard format, Dataset Setup, probe, first import (DM-3);
- `docs/sources.md`: service account, UNC paths, `MPCP_SOURCE_ROOTS`, status codes (DM-5);
- the master template Instructions sheet explains `#CLEAR` and blank-keeps-value.

**C.10 Engineering requirements (Eng review).** Where other sections differ, this section wins. Each item names the finding it fixes (E = this review; code facts were read from the repository).

**Locking and concurrency.**
- **E1. Commits must not block readers.** Today's databases use the rollback journal (`journal_mode=delete`, read-only check of `data/logistics.db` and `data/master.db`). The page cache is 2 MB, and `database/runner.py` refuses WAL. A large write transaction spills the cache and takes the EXCLUSIVE lock in the middle of the commit, which blocks every reader (dashboards) until it ends. Therefore:
  - parsing, canonicalising, hashing and the first classification run **before** `BEGIN IMMEDIATE`, with every lookup preloaded into memory maps: employees, owners on date, branches, sectors, and the dataset's `record_key → (row_hash, status, period, emp)`;
  - inside the transaction run only the stale re-check (E6) and the prepared writes;
  - the import connection sets `PRAGMA cache_size = -<MPCP_IMPORT_CACHE_MB × 1024>` (default 256 MB) and `temp_store = MEMORY`, so the transaction does not spill before COMMIT;
  - WAL stays off. It would need runner and backup changes, and it would lose the atomic dept + master commit that audit logging relies on.
  - Verify: T36 (a dashboard GET and a login during a 200k commit each return in < 1 s, with no `Busy`).
- **E2. Keep master.db locked for milliseconds only.** Every login writes `users` in master.db (`app.py:3901-3909`). Batch tables for dataset and department-master kinds stay in the department DB. Writes to the attached master DB (`audit_log`, departments/lookups batches) are the last statements before COMMIT, so one department's import never makes logins or other departments fail. Verify: T36.
- **E3. One cross-process "import running" marker.** `tools/import_file.py` and `tools/refresh_source.py` run as separate processes while the app is running. Unlike `migrate.py`/`restore.py`, they do **not** refuse when `_cli.app_running()` is true. The marker lives in the department DB:
  - Commit starts with a short transaction that compare-and-sets `import_batches.status` from `previewed`/`awaiting_review` to `committing`, setting `committing_pid`, `committing_host` and `committing_started_at`. If no row changes, the batch is not committable.
  - `before_request` refuses every write to that department with `import_running` (409, `Retry-After: 30`, batch link, starter and start time) while a `committing` batch exists. This check is one indexed read.
  - A `committing` row whose process is gone, or which is older than `MPCP_COMMIT_STALE_MINUTES` (15), is marked `failed` (reason `commit_interrupted`) at app start and by the next commit. A rolled-back transaction has written nothing, so this is safe.
  - Verify: T44.
- **E4. A double commit returns the same result.** A second commit of the same batch during the first gets `import_running`; after the first ends, it gets the stored result. Verify: T45.
- **E5. Committable statuses.** Commit accepts `previewed` and `awaiting_review`; any other status gets `batch_not_committable`. The C.9 status enum gains `committing`.

**Classification and state.**
- **E6. The stale-preview re-check covers more than row outcomes.** The batch stores `basis_json` at preview:
  - the dataset definition version and its CP links;
  - the FY lock state of every touched FY;
  - a hash of the ownership rows used;
  - `outcome_digest`, the SHA-256 of the per-row outcome vector, because unchanged rows are not stored row by row.

  At commit, any difference gives `preview_stale` and says which part changed.
- **E7. A moved record re-derives both of its keys.** A refresh can change a record's `Emp_Code` or `Event_Date`, so its (employee, CP, month) key or its FY can change.
  - The derivation key set is the union of the **old and new** keys of every updated, deactivated, reactivated or undone record.
  - An update is rejected (`fy_locked`) when the old or the new period is in a locked FY.
  - Verify: T46.
- **E8. Held reviewed months and Keep-manual keys.**
  - A record change in a held reviewed month (OD-DM14 not ticked) is applied to `ds_records`, which always mirror the latest accepted file. The key's `perf` row is **not** re-derived. The key goes into `ds_held` until **Re-derive now** or a later ticked batch.
  - Keep-manual keys (`ds_conflicts.state='keep_manual'`) are treated the same way.
  - Both kinds of key are excluded from the T25 equality check and listed.
  - The drill-through footer for such a key reads "Held: result from batch X; N record changes not yet applied" instead of "Counted = result total".
  - Verify: T47.
- **E9. Canonical keys and hashes.**
  - Before keying and hashing: values are trimmed and NFC-normalised; `Company` and `CP_Ref` are upper-cased; integer-valued numbers become integer strings (`10000.0` → `10000`); dates become ISO `YYYY-MM-DD`.
  - The record key is the JSON array `[Company, Doc_No, Doc_Line, CP_Ref]`, so separators cannot collide.
  - `row_hash` hashes the same canonical form.
  - Verify: T48 (the same data as xlsx, then as CSV, is all `unchanged`).
- **E10. History of people and CPs who have since left or closed.**
  - `Emp_Code` must resolve to an employee of the department (soft-deleted rows included) who owned `CP_Ref` on `Event_Date` in `cp_assignments`. If more than one row matches, the row is rejected as `ambiguous_emp`.
  - An employee inactive today, or a CP closed today, is a **warning**. A CP that is deleted or not linked to the dataset is rejected.
  - A transferred employee's records stay with the `emp_id` that owned the CP on that date.
  - Verify: T49.
- **E11. One definition of "clean"** (used by `import_file --commit-if-clean`, D.3 and DM-6):
  - zero rejected rows;
  - no structure change;
  - not FULL REPLACEMENT;
  - no open decision other than held reviewed months, which stay held under E8;
  - the E13 drop check passes.
- **E12. Dates.**
  - Accepted forms: Excel date cells and ISO `YYYY-MM-DD` text. Other text dates are rejected (`date_format`) unless the dataset definition sets `date_format`.
  - A time part is dropped. Dates are taken as Nepal local time, as the report produces them.
  - The supplied M steps emit ISO.
- **E13. Guard against an empty or truncated file.**
  - `needs_review` (a decision for a `datasets.manage` holder) when the file's row count in the coverage window drops by more than `MPCP_DROP_REVIEW_PCT` (20 %) against the last committed batch for the same window.
  - Rejected (`window_inconsistent`) when `Window_From`/`Window_To` differ between rows.
  - A warning when the file's `Event_Date` span covers less than half of the window.
  - Verify: T50.
- **E14. Reviewed-month lag per dataset.** A dataset definition can set `reviewed_month_lag` (`MPCP_REVIEWED_MONTH_LAG` is only the default). The recommended value is the dataset's longest compliance threshold rounded up to whole months, for example 2 for Custom Clearance (BOE ≤ 45 days). This is presented under OD-DM14 and is not a new scoring rule.
- **E15. `source` follows the last writer.**
  - Any non-derivation write to a `perf` row sets `source='manual'`. This includes edits made after a dataset is deactivated.
  - Adoption by a new dataset (C.7) takes only rows whose `source` is still `dataset:*`.
  - Derivation counts only records of the dataset currently linked to the CP (`ds_cp_links`), so old and new datasets never double-count during a hand-over.
  - Verify: T51.

**Structure.**
- **E16. Engine owns the batch; kinds own their tables.**
  - `import_engine` owns the batch lifecycle: limits, read, status, TTL, the E3 marker, the stale check, reconciliation, audit, undo bookkeeping.
  - Each kind is an adapter with four calls: `parse_row`, `classify(conn, rows, maps)`, `apply(conn, plan)` and `undo(conn, batch)`. The master adapters live in `master_import.py`, the dataset adapter in `dataset_service.py`.
  - This replaces a stage-by-stage pipeline in which every stage knew every table.
- **E17. One list of perf writers.** A structural test scans `app.py` and `services/` for `INSERT`/`UPDATE`/`DELETE` on `perf`. It fails when a write site is not in the guarded allowlist. That list is `_upsert_perf`, `PUT`/`DELETE /api/perf/<pid>`, `/api/perf/bulk_delete`, `_whole_fy_delete` and derivation. A new writer therefore cannot skip `assert_not_dataset_fed`. Verify: T52.
- **E18. Whole-FY deletes are guarded too.** `/api/perf/bulk_delete_fy`, `POST /api/cache/<fy>/clear` and `DELETE /api/cache/<fy>` all call `_whole_fy_delete` (`app.py:1279`), so they come under the C.7 guard. A bulk or whole-FY delete that would touch a guarded row is refused as a whole with `dataset_fed_cp`, listing the datasets. Verify: T30.
- **E19. Schema for promised state** (C.7, F.7.4, F.7.6):
  - `ds_cp_links(cp_id PRIMARY KEY, dataset_id)`. The guard reads it with one indexed lookup per write, and its primary key enforces `cp_already_linked`.
  - `import_decisions(batch_id, record_key, kind, value_json, reason, decided_by, decided_at, basis_hash)`. A changed `basis_hash` marks the decision **re-check needed**.
  - `ds_conflicts(id, cp_id, emp_id, period_key, perf_id, state, resolved_by, resolved_at, reason)`, with state `open` | `keep_manual` | `replaced` | `released`.
  - `ds_held(dataset_id, emp_id, cp_id, period_key, since_batch)`.
  - `perf_datasets.is_current`, with a partial unique index so that only one version per code is current.
- **E20. Ownership rules.**
  - Owner removal and replace-owners edit **both** legacy tables that `reconcile` reads (`cp_owners` and `emp_cps`, `assignment_service.py:22-25`).
  - "No overlapping owner" for back-dating means no overlapping interval for the same (CP, employee) pair; co-owners are allowed.
  - At most one `is_primary` per CP.
  - Verify: T53.

**Performance.**
- **E21. Derivation cost.** `update_cache()` runs `COUNT(*)` per call (`submission_service.py:74`), so it stays out of `_upsert_perf`. `write_result` still calls it, and derivation calls it once per touched FY. Derivation computes every touched key with one grouped query on `ix_ds_records_cp`.
- **E22. Parse memory.** openpyxl loads sharedStrings fully, even in read-only mode. At most `MPCP_IMPORT_PARSE_SLOTS` (2) parses run at once; others wait with "queued". Verify: T36.

**Security.**
- **E23. Hardened xlsx reading.**
  - Every XML part MPCP parses itself (`workbook.xml`, rels, `xl/tables/*.xml`) uses `defusedxml` (OD-DM10).
  - A table maps to its sheet through `workbook.xml`, the workbook rels and the sheet rels.
  - Uncompressed limits are enforced by counting decompressed bytes while streaming, never from the zip header sizes.
  - The legacy CSV routes get the same row cap.
- **E24. Windows path checks for sources.**
  - Junctions and reparse points are resolved, as well as symlinks.
  - Case, `\\?\` and UNC forms are normalised.
  - Alternate data streams (`:` after the drive) are rejected.
  - After opening, the handle's final path (`GetFinalPathNameByHandle`) is re-checked against `MPCP_SOURCE_ROOTS`.
  - The process account name in `source_unavailable` is shown only to master_admin.
  - Verify: T20.
- **E25. Read scope by kind.**
  - `GET /api/imports` and `/api/imports/<batch>`: dataset batches need `perf.import`, department-master batches need `masters.import`, departments/lookups batches need `masters.manage`.
  - Undo of a departments/lookups batch needs `masters.manage`.
  - Verify: T21.
- **E26. Formula-safe CSV.** In every export, a string cell starting with `=`, `+`, `-`, `@`, tab or CR is prefixed with `'`. Numbers are never altered. Verify: T18.

**Smaller items.**
- **E27.** Master undo also refuses when a row inserted by the batch has since gained references (the `_KINDS` soft-delete rules), for example perf rows or assignments for an inserted employee. Sector inserts stay `undo_not_supported`. The Undo dialog notes that with a rolling-window refresh, usually only the latest batch can be undone.
- **E28.** Missing-flag logging records only transitions into or out of `missing`, so `import_batch_rows` does not grow with the stale set.
- **E29.** The first import onto CPs with historical manual rows offers a bulk **Keep manual** / **Replace with derived** for all conflicts of the batch (`POST /api/datasets/conflicts/resolve_bulk`, `datasets.manage`, audited). Verify: T23.
- **E30.** `_upsert_perf` and `check_write` are extracted in DM-1a, where the atomic legacy perf imports first need them. Those imports become all-or-nothing per file, and their route help says so. `tools/_cli.py` gains exit-code helpers for 2 (usage) and 3 (`needs_review`). Verify: T42.

### D. External file source design

**D.1 What the server can and cannot read.**
- MPCP reads a file only with the **operating-system identity of the MPCP process, on the machine where MPCP runs.** A path is meaningful only on that machine.
- `C:\Users\someone\Desktop\x.xlsx` on an administrator's PC is **not** readable by the server unless MPCP runs on that PC. That PC must also be switched on when the refresh runs.
- `\\CompanyServer\MPCP_Data\Performance\...` (UNC) is readable if the server is a Windows machine on the company network and the MPCP process account has read permission on the share.
- When MPCP runs interactively (`python app.py`) that is the logged-in user. As a Windows service or scheduled task it needs a **dedicated domain service account** with read-only share permission.
- Mapped drive letters (`Z:\`) belong to one logon session and are invisible to services, so registrations must use UNC paths. Drive letters are rejected unless they are local fixed disks.
- A cloud host (the deferred HuggingFace deployment) **cannot** reach company shares at all. External sources therefore require on-premises hosting (OD-DM1). Manual upload works in both.

**D.2 Registration.** The registration form (master_admin only, capability `sources.manage`) records:
- name;
- UNC or local path;
- dataset (and its definition version);
- sheet and table name (or CSV delimiter and encoding);
- coverage-window rule (read the `ReportRange` table, or "trailing N days");
- enabled flag.

**The path must resolve under an allowlisted root** configured on the server (`MPCP_SOURCE_ROOTS`, a list of UNC or local directories). This stops a registration from reading `data\master.db`, `secret.key` or any other server file. Only `.xlsx` and `.csv` are accepted. Symlinks and `..` are resolved before the root check.

A source cannot be saved until a **preview** succeeds. The preview reads the file, shows headers and the first 20 rows, runs the key-uniqueness check and lists every value MPCP would reject (C.8).

**D.3 Refresh process (manual first).**
1. Stat the path. If it is unreachable: status `unavailable`, with the OS error class (not found, access denied, network path), and no import.
2. **Change detection:** compare mtime, size and SHA-256 with the last successful refresh. If they are identical: status `no_change`, a history row is written and nothing else happens.
3. **Lock and partial-write safety:**
   - copy the file to a temporary file under `data/imports/<batch>/`, retrying 3× with back-off when it is locked (the temporary copy is deleted after parsing, OD-DM12);
   - require two stats 2 s apart to agree, so a file Excel is still saving is not read;
   - report "open in Excel by another user" when a `~$` owner file is present but continue, because reading a saved copy is safe;
   - verify that the copy opens as a valid zip/xlsx.
4. Run the **same** pipeline as a manual upload (C.6 validation → preview counts).
5. A manual refresh shows the preview and waits for Confirm. A scheduled refresh (later phase) auto-commits only when the batch is clean as defined in C.10 E11. Otherwise it stops at `needs_review`.
6. Record status (`ok`, `no_change`, `needs_review`, `failed`, `unavailable`), counts, error detail, duration, `last_success_at`, and the retained mapped-columns copy of each successful refresh (OD-DM12).

**D.4 Structure changes.**
- A missing or renamed C.0 column → status `failed`, reason `structure_changed`, with expected and found headers.
- Extra columns → a warning only.
- Reordered columns are harmless, because columns are read by header.

**D.5 Scheduled refresh (later phase).** Windows Task Scheduler runs `python tools/refresh_source.py --source <id> --yes --json` under the service account (exit codes in C.9). This reuses the `tools/_cli.py` contract (exit codes, `--yes`, JSON output). It does not use an in-process scheduler, because MPCP is a single process holding the app lock.

### E. Database change proposal (one migration per phase, through the existing runner, each with its pre-migration backup)

**Reused as-is:**
- `perf` and `write_result` (its upsert body is extracted into `_upsert_perf`, which derivation reuses);
- `cp_versions`/`mp_versions`, `cp_assignments`/`mp_assignments`;
- `audit_log` via `log_audit(conn=...)`;
- `backup.create_backup` (`pre-delete` pinned kind for FULL REPLACEMENT);
- `masters` lookups, the `locations`/`employees`/`cps` keys, the FY lock in `perf_cache`, `calendar_service`;
- `ApiError` problem+json, the `_import_summary` outcome shape, and `showImportResults()` in the UI.

**Migrations:**
- `m0005_imports` (DM-1): `import_batches` and `import_batch_rows` in the department DBs, and through a master-target step in master.db; the sector/role unique indexes.
- `m0006_datasets` (DM-3): `perf_datasets`, `ds_records`, `ds_record_history`, `ds_cp_links`, `import_decisions`.
- `m0007_perf_source` (DM-4): `perf.source`, `ds_conflicts`, `ds_held`.
- `m0008_sources` (DM-5): `ext_sources`.

Combined DDL:

```sql
CREATE TABLE import_batches(
  id TEXT PRIMARY KEY, kind TEXT NOT NULL,             -- C.9 kind slug, e.g. 'employees' | 'dataset/<code>'
  dataset_id TEXT, dataset_version INTEGER, source_id TEXT,
  file_name TEXT, file_sha256 TEXT, file_size INTEGER, stored_path TEXT,
  mode TEXT NOT NULL, coverage_from TEXT, coverage_to TEXT,
  status TEXT NOT NULL,                                 -- C.9 enum: previewed|awaiting_review|committing|committed|failed|expired|rolled_back
  counts_json TEXT, error TEXT, backup_id TEXT,
  created_by TEXT, created_at TEXT, committed_by TEXT, committed_at TEXT,
  expires_at TEXT,                                      -- previewed batches expire 24 h after preview
  committing_pid INTEGER, committing_host TEXT, committing_started_at TEXT,   -- C.10 E3 marker
  basis_json TEXT, outcome_digest TEXT                  -- C.10 E6 stale check
);
CREATE INDEX ix_import_batches_status ON import_batches(status);
CREATE TABLE import_batch_rows(
  id INTEGER PRIMARY KEY AUTOINCREMENT, batch_id TEXT NOT NULL,
  row_no INTEGER,                                       -- file row; NULL for entries with no file row
  entity TEXT NOT NULL,                                 -- file_row|ds_record|perf|master:<table>|owner:<table>|link:<table>
  record_key TEXT,
  outcome TEXT NOT NULL,                                -- new|updated|unchanged|reactivated|skipped|duplicate|rejected|missing|deactivated|removed
  reason TEXT, before_json TEXT, after_json TEXT
);
CREATE INDEX ix_import_batch_rows ON import_batch_rows(batch_id, row_no);
CREATE TABLE perf_datasets(
  id TEXT NOT NULL, version INTEGER NOT NULL, code TEXT NOT NULL, name TEXT NOT NULL,
  kind TEXT NOT NULL DEFAULT 'event', definition_json TEXT NOT NULL,
  active INTEGER DEFAULT 1, is_current INTEGER DEFAULT 0, change_counter INTEGER DEFAULT 0,
  created_by TEXT, created_at TEXT, PRIMARY KEY(id, version)
);
CREATE UNIQUE INDEX ux_perf_datasets_code ON perf_datasets(code, version);
CREATE UNIQUE INDEX ux_perf_datasets_current ON perf_datasets(code) WHERE is_current = 1;
CREATE TABLE ds_records(
  id INTEGER PRIMARY KEY AUTOINCREMENT, dataset_id TEXT NOT NULL, record_key TEXT NOT NULL,
  row_hash TEXT NOT NULL, data_json TEXT NOT NULL, company TEXT, event_date TEXT,
  period_key TEXT, location_code TEXT, sector_code TEXT,
  cp_id TEXT NOT NULL, emp_id TEXT NOT NULL, status TEXT NOT NULL, raw_status TEXT,
  first_batch TEXT, last_batch TEXT, missing_since TEXT,
  deactivated_at TEXT, deactivated_by TEXT, deactivated_reason TEXT,
  UNIQUE(dataset_id, record_key)
);
CREATE INDEX ix_ds_records_period ON ds_records(dataset_id, period_key);
CREATE INDEX ix_ds_records_cp ON ds_records(cp_id, period_key, emp_id);   -- one CP, employee and status per record (C.0)
CREATE TABLE ds_record_history(
  id INTEGER PRIMARY KEY AUTOINCREMENT, record_id INTEGER NOT NULL, batch_id TEXT NOT NULL,
  old_hash TEXT, old_data_json TEXT, changed_at TEXT
);
CREATE TABLE ds_cp_links(cp_id TEXT PRIMARY KEY, dataset_id TEXT NOT NULL);      -- one active dataset per CP
CREATE TABLE import_decisions(
  batch_id TEXT NOT NULL, record_key TEXT NOT NULL, kind TEXT NOT NULL,
  value_json TEXT, reason TEXT, decided_by TEXT, decided_at TEXT, basis_hash TEXT,
  PRIMARY KEY(batch_id, record_key, kind)
);
CREATE TABLE ds_conflicts(                                 -- m0007
  id TEXT PRIMARY KEY, cp_id TEXT NOT NULL, emp_id TEXT NOT NULL, period_key TEXT NOT NULL,
  perf_id TEXT, state TEXT NOT NULL,                       -- open|keep_manual|replaced|released
  resolved_by TEXT, resolved_at TEXT, reason TEXT, UNIQUE(cp_id, emp_id, period_key)
);
CREATE TABLE ds_held(                                      -- m0007
  dataset_id TEXT NOT NULL, emp_id TEXT NOT NULL, cp_id TEXT NOT NULL, period_key TEXT NOT NULL,
  since_batch TEXT NOT NULL, PRIMARY KEY(dataset_id, emp_id, cp_id, period_key)
);
CREATE TABLE ext_sources(
  id TEXT PRIMARY KEY, name TEXT NOT NULL, path TEXT NOT NULL, dataset_id TEXT NOT NULL,
  sheet TEXT, table_name TEXT, csv_options TEXT, window_rule TEXT, enabled INTEGER DEFAULT 1,
  last_status TEXT, last_error TEXT, last_checked_at TEXT, last_success_at TEXT,
  last_sha256 TEXT, last_mtime TEXT, last_size INTEGER,
  created_by TEXT, created_at TEXT, deleted_at TEXT
);
ALTER TABLE perf ADD COLUMN source TEXT;                -- NULL = legacy, never backfilled
CREATE UNIQUE INDEX ux_sectors_code ON sectors(code COLLATE NOCASE);   -- after a case-insensitive duplicate precheck (none today)
CREATE UNIQUE INDEX ux_roles_code ON roles(code COLLATE NOCASE);       -- after a case-insensitive duplicate precheck (none today)
```

**Migration strategy:**
- Every migration is additive only. No existing row is changed. Each is applied once, as recorded in `schema_migrations`, so each phase ships its own migration.
- The unique indexes on `sectors`/`roles` run a duplicate precheck first. If duplicates exist, the migration aborts with a `migration_report` listing them, as `m0003` did.
- It is dry-run on copies with `tools/migrate.py --dry-run`, then applied with the automatic pinned pre-migration backup.
- Rollback is a restore from that backup.

### F. UI/UX proposal

The existing **Data Manager** tab already has sub-tabs (Performance Records, FY Cache Manager, Bulk Delete). Four sub-tabs are added there, using the existing table, button, `confirmDestructive`, `showImportResults` and `apiFetch` patterns. There is no new navigation tab and no new styling system.

1. **Master Upload:**
   - choose the master type (only types the user may import are listed);
   - **Download template**: an xlsx with an instruction row, data validation lists drawn from `masters`, and an example row on a separate sheet so data starts at row 2;
   - choose a file.
   - **Preview**:
     - summary chips: Total / New / Updated / Unchanged / Duplicate / Rejected;
     - a table filtered by outcome;
     - updated rows show field-level old → new;
     - sensitive changes are in their own section, each with a tick box and a reason field;
     - "Download rejected rows" exports a CSV that is formula-safe.
   - **Import**: a confirmation dialog repeats the counts.
2. **Performance Datasets:**
   - choose a dataset (it shows key, CP links and last import);
   - Download template;
   - Upload;
   - the preview adds the coverage window, the key-uniqueness result, "Missing from source: N" and the rejected rows grouped by reason (C.8);
   - the mode is chosen **before** Upload, as a radio group next to the file picker. UPSERT is preselected, INSERT ONLY is also offered, and FULL REPLACEMENT is shown to dept_admin only. Changing the mode re-runs the preview, and the preview header names the mode ("Preview — UPSERT"); see F.7;
   - Confirm;
   - a result panel shows the counts and links to the batch.
   - Dataset definitions are edited in Dataset Setup (F.7 item 7).
3. **External Sources** (shown to `perf.import` holders as a read-and-refresh list; Register, Edit and Delete only with `sources.manage`):
   - a list with Status / Last success / Last check / Error;
   - **Register** (path, dataset, sheet/table, window rule) → mandatory **Preview** → Save;
   - **Refresh now** (perf.import holders of that department) → the preview → Confirm;
   - per-source history.
4. **Import History:**
   - every batch (master, dataset, source refresh) with who, when, file name and hash, mode, counts and status;
   - drill-down to row outcomes;
   - **Undo batch** (dept_admin, with a reason). It is refused (`batch_undo_blocked`) if any later batch touched the same keys, or if any entity's current values differ from the batch's `after_json` (a later UI edit, deactivation, recompute or lock). Undo never overwrites a later change. Everything runs in one transaction:
     - **Dataset batch:**
       - records the batch created are **deactivated** (reason `undo <batch>`), never deleted;
       - updated records get their before-image back from `ds_record_history`;
       - `missing_since` flags set by the batch are cleared, and flags the batch cleared are set again;
       - records the batch reactivated are deactivated again with their original reason;
       - FULL REPLACEMENT deactivations are reversed;
       - the affected derived `perf` rows are recomputed.
     - **Master batch:**
       - rows the batch inserted are deactivated by each table's own flag: employees, MPs and CPs `deleted_at`; locations, lookup masters and departments `active=0`; role templates `status='inactive'`;
       - a batch that inserted sectors (the one table with no flag column) cannot be undone, and the Undo button says why (`undo_not_supported`);
       - link rows the batch inserted (`emp_locations`, `emp_sectors`, `emp_roles`) are removed. They are the batch's own rows, and their after-image stays in `import_batch_rows`;
       - updated fields get their `before_json` values back, with a new version snapshot (reason `undo <batch>`);
       - owner rows the batch added to the legacy owner tables are removed, and rows it removed are added back. `reconcile` then closes or opens assignments as new rows; effective-dated history is never rewritten.

5. **Drill-through to records** (Reports → MP/CP drill-down): a derived `perf` row (source `dataset:<code>`) shows a "View records" link. It lists the dataset records behind that employee, CP and month, with key, event date, raw compliance value and class. NC records come first, and the list can be exported as a formula-safe CSV. A manager can see which documents or vehicles caused an NC month. The list holds every record behind the row, including pending and excluded ones. Each has a `counted` flag, and the counted subset equals `perf.total`. It reads `ds_records`, joined to the connection's `perf` view.
   - Staff connections already see only their own `perf` rows through the TEMP VIEW created in `get_db` (`app.py:154-180`). In addition, the route checks that the requested row's `emp_id` is the staff user's own employee, and returns 403 otherwise.
   - The new route gets a `POLICY` entry `{GET: reports.view}`.
   - The CSV export of the list is part of this accepted item.

6. **Missing from source** and **Rejected rows** lists (sections of the Performance Datasets sub-tab):
   - **Missing from source**: records flagged missing, with a bulk **Deactivate** that requires a reason.
   - **Rejected rows**: rows rejected for an unknown employee, an employee who is not an owner of the CP on that date, an unknown branch or sector, or an invalid status. Grouped by reason and downloadable for the Power Query owner. **Recompute period** re-runs a period after ownership dates are corrected.
   - Both actions are audited and recompute the affected `perf` rows.

**Capabilities and routes.** Three capabilities are new: `masters.import` (dept_admin, master_admin), `datasets.manage` (dept_admin, master_admin) and `sources.manage` (master_admin). They are added to `ROLE_CAPS`, `GRANTED_BY` and `docs/capabilities.md`. Every route below gets a `POLICY` entry, and T21 checks each one.

| Route | Method | Capability | Phase |
|---|---|---|---|
| `/api/imports/<kind>/template` | GET | `data.read` | DM-1 |
| `/api/imports/preview` | POST | by kind: `masters.manage` (departments, lookups), `masters.import` (department masters, links), `perf.import` (datasets) | DM-1 / DM-3 |
| `/api/imports/<batch>/commit` | POST | same as its preview; FULL REPLACEMENT also needs `perf.delete` | DM-1 / DM-3 |
| `/api/imports`, `/api/imports/<batch>` | GET | scoped by kind (C.10 E25): dataset batches `perf.import`; department master batches `masters.import`; departments/lookups `masters.manage` (row outcomes carry before/after values, so staff and management_viewer are excluded) | DM-1 |
| `/api/imports/<batch>/undo` | POST | `masters.import` (department master batch), `masters.manage` (departments/lookups batch), `datasets.manage` (dataset batch) | DM-1 / DM-3 |
| `/api/datasets`, `/api/datasets/<id>` | GET, POST, PUT | GET `data.read`; writes `datasets.manage` | DM-3 |
| `/api/datasets/<id>/missing`, `/api/datasets/<id>/rejected` | GET | `perf.import` or `datasets.manage` | DM-3 / DM-4 |
| `/api/datasets/conflicts`, `/api/datasets/conflicts/<id>/resolve` | GET, POST | `datasets.manage` | DM-4 |
| `/api/datasets/conflicts/resolve_bulk` | POST | `datasets.manage` (all conflicts of one batch, C.10 E29) | DM-4 |
| `/api/cps/<id>/primary_owner` | POST | `assign.manage` | DM-2 |
| `/api/datasets/<id>/deactivate` | POST | `datasets.manage` (deactivates the **dataset** and releases its CPs) | DM-3 |
| `/api/datasets/<id>/records/deactivate` | POST | `datasets.manage` (bulk-deactivates missing records, with a reason) | DM-3 |
| `/api/imports/<batch>/repreview` | POST `{mode}` | same as its preview | DM-3 |
| `/api/imports/<batch>/decisions` | PUT | `perf.import` for its own batch; reviewed-month, reactivation and conflict decisions need `datasets.manage` | DM-3 |
| `/api/imports/<batch>/submit_review` | POST | `perf.import` | DM-3 |
| `/api/imports/pending_review_count` | GET | `datasets.manage` | DM-3 |
| `/api/imports/<batch>/rejected.csv` | GET | same as `/api/imports/<batch>` | DM-1 |
| `/api/datasets/<id>/expected_columns.csv` | GET | `perf.import` | DM-3 |
| `/api/datasets/<id>/held_months/rederive` | POST | `datasets.manage` | DM-4 |
| `/api/datasets/conflicts/<id>/release` | POST | `datasets.manage` (undoes a Keep manual) | DM-4 |
| `/api/datasets/records.csv` | GET | same as `/api/datasets/records` | DM-4 |
| `/api/cps/<id>/owners/<emp_code>/valid_from` | POST | `assign.manage` (audited back-dating, only to a date with no overlapping owner) | DM-4 |
| `/api/datasets/<id>/recompute` | POST | `datasets.manage` | DM-4 |
| `/api/datasets/records` | GET | `reports.view` (staff: own rows only) | DM-4 |
| `/api/sources`, `/api/sources/<id>` | GET, POST, PUT, DELETE (soft) | GET `data.read`; writes `sources.manage` | DM-5 |
| `/api/sources/<id>/preview` | POST | `sources.manage` | DM-5 |
| `/api/sources/<id>/refresh` | POST | `perf.import` | DM-5 |

Errors use the existing problem+json codes and are shown next to the field or row. New codes and their fix text are listed in C.9 and go in `docs/errors.md`: `file_too_large`, `file_type`, `structure_changed`, `duplicate_key_in_file`, `invalid_status`, `preview_stale`, `batch_expired`, `batch_not_committable`, `decisions_required`, `reconciliation_failed`, `import_running`, `source_locked`, `source_unavailable`, `source_outside_roots`, `batch_undo_blocked`, `undo_not_supported`, `dataset_fed_cp`, `cp_already_linked`, `backup_failed`.

**F.7 Design specification (Design review).** Where F.1-F.6 and this section differ, this section wins. The screens are admin utility screens (OPERATE): calm, dense and readable, using the existing CSS variables in `index.html` (`--surface`, `--text`, `--muted`, `--red`, `--amber`, `--green`, `--radius`). No new styling system.

1. **Flow.** Every import follows one linear flow inside its sub-tab: choose dataset or master type → choose mode → choose file → **Preview** (inline panel, not a modal) → resolve blockers and decisions → **Confirm** → result panel.
2. **Preview layout, top to bottom:**
   1. a red **Blocks commit** banner listing every reason (structure changed or standard columns missing, duplicate keys, missing decisions), each with a jump link;
   2. **Needs your decision**: every tick box and reason field, grouped by type (sensitive changes, reactivations, reviewed-month changes, conflicts);
   3. **Effect on results**, for example "Derived results: 42 employee-months change; 3 move C → NC; 2 held (reviewed months)", linking to an old → new table per employee / CP / month;
   4. record-count chips with display labels (item 13);
   5. the row table:
      - paginated on the server at 100 rows per page;
      - filtered by outcome and searchable by key;
      - updated rows show the old → new value of each changed field.

   Two existing helpers change:
   - `showImportResults` (index.html:6771) stays only for the five legacy routes, and its "Download rejected rows" CSV becomes formula-safe.
   - `confirmDestructive` (index.html:3318) gains `reasonRequired` and a custom `backupText`, because FULL REPLACEMENT deactivates rather than deletes. The typed confirmation string is `<DATASET_CODE> <from>..<to>`, written in AD, the calendar the window is shown in.
3. **Hand-off when the uploader cannot finish.** A `perf.import` holder (dept_head) cannot tick reviewed months or reactivations, or resolve conflicts. When the preview needs any of these, it shows **Needs admin** with a **Send for review** button.
   - The batch stays previewed with the status `awaiting_review`, a new value of `import_batches.status`.
   - Its 24 h expiry is paused, for at most 7 days.
   - A count badge appears on the Data Manager tab and on the sub-tab for `datasets.manage` holders.
   - The admin opens the batch from Import History and resumes it in the same preview.
4. **Needs attention strip** at the top of Performance Datasets, filterable by dataset. It has one card per queue, each with a count:
   - **Missing from source**;
   - **Rejected rows to fix in the report**, grouped by reason (unknown employee, not an owner of the CP on that date, unknown branch or sector, invalid status), downloadable for the Power Query owner;
   - **Conflicts** (manual-row);
   - **Held months**: reviewed months whose new values were not ticked, with **Re-derive now**;
   - **Batches awaiting review**.

   Each card opens its list, and each list states the fix. For example, a "not an owner of the CP on that date" group links to that CP's owners.
5. **Long operations.**
   - Confirm is disabled on the first click.
   - Progress text sits in an `aria-live="polite"` region: "Importing 200,000 rows… do not close this tab".
   - If the client times out, the page polls `GET /api/imports/<batch>` and shows the final status instead of an error.
   - While a commit runs, the department shows a banner: "Import running (started by X at 14:02)".
   - Other write requests to that department get `import_running` (409) at once, with that message. They do not wait for the 5 s SQLite busy timeout (`MPCP_BUSY_TIMEOUT_MS`, `database/core.py`) and then fail as Busy. Quick Entry shows the same banner.
6. **Decisions survive re-preview.**
   - Ticks, reasons and classifications are stored per (batch, record key, decision type). They are re-applied after a stale re-preview.
   - A decision whose underlying values changed is marked **re-check needed** and is not silently dropped.
   - `preview_stale` says what changed: "3 rows changed since your preview because of edits by X at 14:02".
7. **Dataset Setup**: a separate admin-only sub-tab (`datasets.manage`). Every report uses the C.0 layout, so setup is one short form:
   - code and name, allowed companies, `source_system`;
   - the CPs the dataset may feed;
   - document key (`Doc_No` or `Doc_No + Doc_Line`);
   - window source;
   - extra columns to keep.

   Uploading a sample checks the standard header and shows the first 20 rows with their validation results. The key choice is read-only after v1.
8. **Messages and empty states.**
   - **Data Model-only workbook:** if `xl/model/` exists and no matching table exists in `xl/tables/*`, show: "This workbook keeps its data in the Excel Data Model, which MPCP cannot read. Load the query `Report_STPL_GDR` into a worksheet table, or export it as CSV." The message links the DM-0 steps.
   - **No dataset defined:** "No datasets yet. A dept admin creates one in Dataset Setup."
   - **Dataset with no CP links:** "This dataset feeds no CP yet; records are stored but no results change."
   - **No sources:** "No external sources registered."
   - **No history:** "No imports yet."
   - **Zero rows after filters:** "No rows match this filter."
9. **Result panel.**
   - Green "Committed: 1,204 new, 88 updated". When rows were rejected it is amber instead: "Committed with exceptions: 14 rejected", with the formula-safe rejected-rows CSV.
   - It shows the score impact ("42 employee-months updated, 3 now NC"), each linked to "View records".
   - It has **Undo this batch**, disabled with its reason when undo is blocked.
10. **Undo.** A confirmation lists what will be reverted: counts per entity and the months re-derived. `batch_undo_blocked` and `undo_not_supported` name the blocking batch, entity or edit, with who and when, and link to it.
11. **Two percentages (OD-DM5 option a).**
    - The row badge reads "NC (row rule ≥ 95 %)".
    - The secondary text reads "Records: 470 / 500 compliant (94.0 %)".
    - A tooltip explains both.
    - The same labels appear on dashboard cards, the MP/CP drill-down and View records.
12. **Calendars.**
    - Dates are shown as AD with BS in brackets: "2026-04-15 (2083-01-02)".
    - Date pickers and the typed confirmation string use AD.
    - FY and month labels use BS, as today.
13. **Outcome display labels.** One table maps internal codes to labels and one-line tooltips. It is used in previews, result panels and Import History.

    | Internal code | Label | Tooltip |
    |---|---|---|
    | `new` | New | "Not in MPCP before; will be added" |
    | `updated` | Updated | "Values changed since the last import" |
    | `unchanged` | Unchanged | "Same as stored; nothing written" |
    | `reactivated` | Reactivate | "Was deactivated; returns only if ticked" |
    | `skipped` | Skipped | "Reactivation not ticked" |
    | `duplicate` | Duplicate key | "Key appears more than once in this file" |
    | `rejected` | Rejected | "See reason" |
    | `missing` | Missing from source | "In MPCP, inside the window, not in this file" |
    | `deactivated` | Deactivated | "Taken out of counts, not deleted" |
    | `removed` | Removed | "Derived result removed, restorable by Undo" |

    The legacy routes keep their API names (added / replaced / skipped), and the UI shows them through the same table.
14. **Templates.**
    - Master templates have sheet `Data` (headers in row 1, data from row 2), sheet `Instructions` and sheet `Example`.
    - The reader finds the header row by name and takes every row after it. Old templates whose example rows sit in the data area therefore show those rows as `new` in the preview, where the user can see and remove them, instead of losing or skipping a row silently.
    - Datasets use the C.0 header. **Expected columns** downloads it as a CSV with the header and one example row, plus the M steps that add the columns.
15. **Primary owner.** A "Primary" star toggle in the owners list of the CP edit modal calls `POST /api/cps/<id>/primary_owner`.
16. **Drill-through.**
    - Columns: Key, Event date, Branch, Sector, Raw status, Status, Counted, Employee.
    - Pending and excluded rows are muted, with a reason tag.
    - A footer reads "Counted: 470 = result total 470". For a held or Keep-manual key it reads "Held: result from batch X; N record changes not yet applied" (C.10 E8).
    - The list is paginated at 100 rows.
    - Staff who are refused see: "You can only view records behind your own results."
17. **Accessibility.**
    - Each tick box and reason field has a label tied to its row key (`aria-label="Reason for <key>"`).
    - A blocked Confirm shows its reason as visible text beside it, not only reduced opacity.
    - Progress and stale states use `aria-live`.
    - Filter chips are buttons with `aria-pressed`.
    - Focus returns to the triggering control after every dialog.
    - Text contrast stays ≥ 4.5:1 using the existing `--text` / `--muted` on `--surface`.
18. **Who sees which sub-tab.**

    | Sub-tab | Visible with |
    |---|---|
    | Master Upload | `masters.import` or `masters.manage` |
    | Performance Datasets | `perf.import` |
    | Dataset Setup | `datasets.manage` |
    | External Sources | `perf.import` |
    | Import History | any import capability |

    Staff and management_viewer see none of the new sub-tabs.
19. **Responsive.**
    - These are desktop-first admin screens (≥ 1024 px).
    - Below 768 px, preview and drill-through tables scroll horizontally inside their panel, with a sticky key column.
    - Confirm and Cancel become full-width buttons at the bottom.
    - Touch targets are at least 44 px.

### G. Testing strategy

All tests run on temporary copies and the synthetic demo databases (`tests/conftest.py` fixtures). **Nothing touches `data/`.**

| # | Scenario | Expected |
|---|---|---|
| T1 | First-time import of a dataset file | All rows `new`. Records stored with only the mapped columns. Derived `perf` per (emp, CP, period) equals a hand-computed count. |
| T2 | Same file uploaded again | All `unchanged`. No writes, no history rows, `perf` byte-identical. |
| T3 | Same file, rows sorted differently | All `unchanged` (identity independent of row order). |
| T4 | Changed values for existing keys | `updated`. History holds the old version. Derived `perf` recomputed for the affected periods only. |
| T5 | New records added | `new`. Others `unchanged`. |
| T6 | Duplicate key twice in one file | Both rows `duplicate`, listed with row numbers. Commit refused. |
| T7 | Missing key field (blank VIN) | Row `rejected: missing key`. |
| T8 | Record absent from a later file, inside the window | Flagged `missing`, still counted, listed. Outside the window: untouched. |
| T9 | Column renamed or missing in source | File `failed: structure_changed` with a diff. No writes. |
| T10 | Invalid date / number / unknown location / unknown CP / locked FY | Row-level rejections with reasons. A locked-FY row never written. |
| T11 | Status outside the four allowed values ("C Partially") | That row is rejected with the value named; the rest commits. |
| T12 | Interrupted import (fault seam after N rows, like `MPCP_TEST_FAULT_RESTORE_AT`) | Nothing written: the DB hash equals the pre-import hash. Batch `failed`. |
| T13 | Two concurrent commits on the same dataset | One commits. The other gets `preview_stale` and must re-preview. No duplicate keys. |
| T14 | Source path unavailable (missing share, access denied) | Status `unavailable` with the error class. No batch rows written. |
| T15 | Source file locked or being written (file held open by a test helper; size changing between stats) | Retry, then `failed: source_locked`, or a successful read of a stable copy. |
| T16 | Rollback / Undo batch | Dataset undo: created records deactivated (not deleted), updated ones restored, missing flags cleared, derived perf recomputed. Master undo: inserts deactivated by the table's flag, sector inserts refused (`undo_not_supported`), link rows the batch added removed, fields restored with a version snapshot, assignments reverted. FULL REPLACEMENT undo re-activates deactivated rows. Reactivations and cleared missing flags reversed. A later batch on the same keys, or any later UI edit to an entity the batch wrote, blocks the undo (`batch_undo_blocked`). |
| T17 | Master upload: blank cell, unknown MP_Ref, soft-deleted key, sensitive change | Blank keeps the value. Unknown MP rejected (no detach). Deleted key rejected. Sensitive change requires a tick. |
| T18 | Formula injection: uploaded `=HYPERLINK(...)`; export of a rejected row starting with `=` | Stored as text. Exported cell prefixed with `'`, in every export: the new rejected-rows CSV, the drill-through CSV, `/api/perf/export` and the legacy `showImportResults` CSV. |
| T19 | Zip bomb / 200k+ rows / non-xlsx renamed to .xlsx | Rejected with `file_too_large` / `file_type` before parsing completes. |
| T20 | Source path outside `MPCP_SOURCE_ROOTS`, or `..` traversal to `data\master.db` | `source_outside_roots`. The file is never opened. |
| T21 | Permissions: staff / management_viewer / dept_head / dept_admin / master_admin on every new route | Matches the policy table. Each denial names the capability. |
| T22 | Dashboards unchanged | Existing dashboard and analytics tests pass unchanged. A derived row renders like a manual row. |
| T23 | Manual row collision | A derived key equal to an existing manual `perf` row → conflict reported, manual row untouched. **Keep manual** leaves it and stops re-reporting. **Replace with derived** overwrites it, audited, with the before-image restorable by Undo. A new dataset replacing an old one adopts the old `dataset:*` rows. |
| T24 | Migration | Dry run on copies of the live DBs, then apply to copies. Row counts and hashes of every existing table unchanged. |
| T25 | Reconciliation after commit | From `counts_json` (unchanged rows are counted, not stored row by row): `file rows = new + updated + unchanged + reactivated + skipped + rejected` (duplicates block the commit; `skipped` = a `reactivated` candidate left unticked). For every (emp, CP, period) key that this batch derived, the counted records equal the derived `perf.total`. Keys reported as manual-row conflicts, Keep-manual keys, held reviewed months (C.10 E8) or locked-FY rows are excluded from the check and listed. A mismatch marks the batch `failed` and rolls back. A batch with a manual-row conflict still commits. |
| T28 | Ownership on date | An `Emp_Code` that became owner of `CP_Ref` only after `Event_Date` is rejected with the reason; after a `Valid_From` back-date on the ownership import, the same file commits. |
| T29 | Reactivation | A key deactivated by undo appears as `reactivated` in the next preview; without the tick it is skipped; with it the record is active again and counted. |
| T30 | Dataset-fed guard | Quick Entry, `POST /api/perf`, both legacy perf imports, `PUT`/`DELETE /api/perf/<pid>` and bulk delete on a dataset-fed CP or derived row return `dataset_fed_cp`; derivation still writes. |
| T31 | Zero-count derived row | Deactivating the last counted records of a derived key removes its row (audited, before-image kept); Undo restores it; dashboard percentages equal those of a dataset without that key. |
| T32 | Legacy routes | Each wrapped route returns today's outcome names; `perf/import_simple` with two rows for one month keeps today's last-wins / second-rejected behaviour; an injected fault leaves the DB unchanged. |
| T33 | One dataset per CP; separate migrations | Linking a CP already linked to another active dataset returns `cp_already_linked`. m0005..m0008 each apply once on copies, in phase order, without changing existing rows. |
| T26 | Drill-through | The list holds every record of the row with a `counted` flag; the counted subset equals `perf.total`. Staff asking for another employee's row get 403. |
| T34 | Dashboard rendering of derived months | With OD-DM5 option (a), a 94 % derived month shows the badge "NC (row rule ≥ 95 %)" and "Records: 470 / 500 compliant (94.0 %)" (labels checked, F.7 item 11); the existing dashboard numbers for manual rows are unchanged. |
| T35 | Reviewed-month changes | A refresh that changes a month older than the previous month lists it in the preview; without the tick that month keeps its values; with it the month is re-derived and audited. |
| T36 | Import performance | A synthetic 200,000-row file previews and commits in ≤ 60 s on the development machine; `import_batch_rows` holds entries only for non-unchanged outcomes. During the commit, a dashboard GET in the same department and a login each return in < 1 s with no `Busy` (C.10 E1, E2); a third parallel parse waits as "queued" (E22). |
| T42 | Refresh exit codes | `refresh_source.py` exits 0 for ok/no_change, 1 for failed/unavailable, 3 for needs_review, 2 for usage, always with a `--json` status line; `import_file.py --commit-if-clean` exits 3 and commits nothing when any row is rejected. |
| T43 | Error contract | Each new code returns problem+json with `instance`, its fix text and `details`. A second commit of a committed batch returns the stored result. An expired batch returns `batch_expired`. `import_running` carries `Retry-After`. The rejected-rows CSV has `reason_code` and `fix` columns and no unkept columns. |
| T37 | Mode before preview | A preview made in INSERT ONLY shows `rejected: exists` for existing keys, and the commit matches it; switching the mode re-runs the preview, not `preview_stale`. |
| T38 | Hand-off | A dept_head preview with a reviewed-month change can be sent for review: status `awaiting_review`, expiry paused, admin badge count 1; the admin ticks it and commits the same batch. |
| T39 | Import running | During a commit, `POST /api/perf/quick` returns `import_running` (409) at once, with the starter and start time, and no `Busy` error appears. |
| T41 | Reference columns | An unknown `Emp_Code`, an employee who does not own `CP_Ref` on `Event_Date`, an unknown `Branch_Code` or `Sector_Code`, or a Status outside the four values each rejects its row with the reason. `Event_Date` on 1 Shrawan lands in month 1 of the new FY. A mismatching `FY` column warns. An employee not linked to the branch warns but still counts. |
| T40 | Decisions persist | A sensitive-change tick and reason survive a re-preview; a decision whose row values changed is marked `re-check needed`. |
| T27 | Probe tool | `python tools/probe_dataset.py FILE --definition docs/datasets/stpl_gdr.json --dept logistics --strict --json` runs before any dataset table exists. It checks the C.0 header and reports duplicates, rejects per reason code and owner-on-date gaps. Exit 0 when clean, 3 with findings, 1 on operational failure, 2 on usage error. It opens the file and the DB read-only and writes nothing (DB hashes unchanged). |
| T44 | Cross-process commit | `tools/import_file.py` commits while the app runs: app writes to that department get `import_running` at once; a `committing` row left by a killed process is marked `failed` (`commit_interrupted`) at the next start, and the DB equals its pre-commit state. |
| T45 | Double commit | Two commits of the same batch at once: one commits, the other gets `import_running`, then the stored result; never `Busy`. |
| T46 | Moved record | A refresh moves a record from M03 to M04 and from employee A to B: both old and new (emp, CP, month) rows are re-derived; a move into or out of a locked FY is rejected `fy_locked`. |
| T47 | Held month | An unticked reviewed-month change updates `ds_records`, leaves that `perf` row unchanged, lists it in `ds_held` and Held months, is excluded from T25, and the drill-through shows the held footer; **Re-derive now** then makes counted = total. |
| T48 | Canonical keys | The same data uploaded as xlsx and then as CSV (Line No_ `10000.0` vs `"10000"`, dates as cells vs text, trailing spaces) gives all `unchanged`; keys `["A|1","2"]` and `["A","1|2"]` differ. |
| T49 | Former staff | Records of an employee soft-deleted today who owned the CP on `Event_Date` are accepted with a warning; two matching employee rows reject the row `ambiguous_emp`. |
| T50 | Truncated file | A file with a valid header and 30 % fewer in-window rows than the last batch stops at `needs_review` and is not auto-committed; differing `Window_From` values reject the file `window_inconsistent`. |
| T51 | Hand edit after dataset deactivation | Editing a `dataset:X` row after X is deactivated sets `source='manual'`; a successor dataset reports it as a conflict instead of adopting it; records of the old dataset are not counted after the hand-over. |
| T52 | Perf writer list | The structural test fails when a new `INSERT`/`UPDATE`/`DELETE` on `perf` appears outside the guarded allowlist. |
| T53 | Ownership tables | Removing an owner present only in `emp_cps` closes its assignment after `reconcile`; back-dating is refused only for an overlapping interval of the same (CP, employee); a second primary owner is refused. |
| T54 | Case-variant keys | `e01` and `E01` in one master file are duplicates; a case-insensitive duplicate in existing sectors/roles aborts the migration with a report. |

Browser checks (gstack `/browse`, demo data, local port) cover:
- each new sub-tab's happy path, preview filtering, the sensitive-change ticks, the FULL REPLACEMENT typed confirmation and the source-unavailable state;
- design-review additions:
  - changing the mode re-runs the preview;
  - Send for review, then resume from Import History as admin;
  - preview pagination with a 200,000-row file;
  - decisions persist across a re-preview;
  - the Data Model-only workbook message;
  - Confirm is disabled after the first click, and the `import_running` banner shows on Quick Entry during a commit;
  - the Needs attention cards' counts match their lists;
  - keyboard-only completion of a preview with decisions.

### H. Implementation roadmap

| Phase | Scope | Files / modules | DB changes | Depends on | Risks | Tests | Acceptance |
|---|---|---|---|---|---|---|---|
| **DM-0 Owner prerequisites** (owner, ~1 day) | Decide the open decisions. Add the C.0 columns to each `Report_*` query (MPCP supplies the M steps, including the unpivot to one row per CP) and load it to a table-only workbook or a CSV. Supply one real file per dataset. | new `tools/probe_dataset.py` (standalone, read-only, own read limits; its reader becomes the first part of `services/import_readers.py`; reuses `tools/_cli.py`) | — | — | Data Model-only workbook stays unreadable | T27 | Each dataset file opens in openpyxl with rows; the probe confirms the C.0 header, zero duplicate keys, and lists every `Emp_Code`, `CP_Ref`, `Branch_Code`, `Sector_Code` and `Status` value MPCP would reject |
| **DM-1 Engine + master upload** (human ~2 wk / CC ~1 day) | `import_engine` (batch lifecycle; kind adapters own their tables, C.10 E16), readers with limits, batch tables, Master Upload + Import History sub-tabs. The five import routes become thin wrappers over the engine, so old templates keep working: `employees/import`, `mps/import_excel`, `cps/import_excel`, `perf/import` and `perf/import_simple`. The Creator preview parser (`/api/mpcp/upload_excel`) only adopts the hardened reader. Fix R5 bugs. | new `services/import_engine.py`, `services/import_readers.py`, `services/master_import.py`; `app.py` routes; `index.html` Data Manager; `permission_service.POLICY`; `docs/errors.md` | none (engine tables arrive with DM-3, see delivery order) | DM-3 | Behaviour change for dept_heads importing MPs/CPs (OD-DM8); old clients posting to old routes | T6, T7, T9, T12, T13, T17–T21, T24, T32 + existing 87 | Every master type previews with correct counts; failed import leaves DB hash unchanged; old routes still return `_import_summary` shape |
| **DM-2 Relationship masters** (~1 wk / ~0.5 day) | Ownership, employee↔location/sector/role links via the engine; additive vs replace owners; sensitive-change acknowledgements | `master_import.py`, `assignment_service` reuse | none | DM-1 | Owner replace closing assignments unexpectedly | T17 + assignment tests | Replace owners closes with `valid_to=yesterday`, matching `reconcile` |
| **DM-3 Dataset records** (~2 wk / ~1 day) | `perf_datasets`, `ds_records`, history, UPSERT/INSERT ONLY, coverage window, missing flags, dataset definition UI, undo batch | new `services/dataset_service.py`; routes; UI | `m0005_imports` + `m0006_datasets` | DM-1a, DM-0 files (builds the engine core, readers, batch tables, Import History and `tools/import_file.py`) | Wrong key choice → false duplicates (caught in preview) | T1–T8, T10, T11, T16, T29, T33 | Re-upload of the same file writes nothing; reordered file unchanged |
| **DM-4 Derivation to perf** (~1.5 wk / ~1 day) | CP links, C.0 validation, derivation through the `_upsert_perf` extracted in DM-1a, `perf.source`, Quick Entry guard, FULL REPLACEMENT with backup | `submission_service`, `dataset_service`, Quick Entry and Reports MP/CP drill-down in `index.html`, new `GET /api/datasets/records` route | `m0007_perf_source`: `perf.source` column | DM-3, OD-DM3/4/5/7 | Scoring semantics (Phase 2 open) | T1, T4, T22, T23, T25, T26, T28, T30, T31 + existing perf tests | Derived perf equals hand count (reconciliation runs inside the commit transaction); dashboards unchanged; manual rows never overwritten; "View records" lists every record with a `counted` flag, and the counted subset equals `perf.total` |
| **DM-5 External sources, manual refresh** (~1.5 wk / ~1 day) | Registration with allowlisted roots, preview-before-save, refresh pipeline, stable copy, status/history, retained copies | new `services/source_service.py`; routes; UI | `m0008_sources`: `ext_sources` | DM-3 (DM-4 for perf effect), OD-DM1 | Share permissions on the host; Excel save races | T14, T15, T20, + T2 via source | Unavailable/locked/changed-structure states shown correctly; no_change detected by hash |
| **DM-6 Scheduled refresh** (optional, ~0.5 wk / ~0.5 day) | `tools/refresh_source.py` CLI + Task Scheduler guide; auto-commit only when clean | `tools/`, `MPCP_DEPLOYMENT_GUIDE.md` | none | DM-5, service account | Unattended commits | CLI contract tests | Dirty refresh stops at `needs_review` |

Each phase: `/verify` green before commit. No phase writes to `data/` during development or testing. Each phase is merged only after the owner sees its demo on synthetic data.

**Delivery order** (CEO review: value first, one dataset first):

1. **DM-0**: time-boxed to 1 week, on **one dataset first** (STPL GDR, the highest volume). MPCP supplies the exact Power Query (M) edit that loads `Report_STPL_GDR` into a table in a separate table-only workbook. **Hard gate:** the probe reports zero duplicate keys on the real file before any dataset work uses real data.
2. **DM-1a, small patch, no engine**:
   - fix the R5 bugs in place (row-3 start, blank-overwrite, unknown MP_Ref detach, silently dropped owner codes);
   - add audit entries to the MP/CP imports;
   - make `perf/import` and `perf/import_simple` atomic per file (one transaction through `_upsert_perf` + `check_write`, which are extracted here, C.10 E30), with the engine's row and size limits.
3. **DM-3**: it builds the engine core (`import_engine`, `import_readers`, batch tables, Import History) together with dataset records, for the one dataset.
4. **DM-4**: derivation, after OD-DM3/4/5/14 are decided. The remaining datasets follow, one at a time, through their own DM-0 probe.
5. **DM-1**: master upload on the engine (the five route wrappers).
6. **DM-2**: relationship masters, ownership import with `Valid_From`, and the set-primary-owner action. DM-4 already ships a single audited back-dating route (`POST /api/cps/<id>/owners/<emp_code>/valid_from`), linked from the `not_owner_on_date` rejected-rows group, because the owner-on-date check (C.0) needs it before DM-2.
7. **DM-5**: only after OD-DM1 is decided as on-prem. At that point it is compared with an on-prem extractor (TODOS.md).
8. **DM-6**: last.

Migration numbers follow delivery order:
- `m0005_imports` and `m0006_datasets` ship with DM-3;
- `m0007_perf_source` ships with DM-4;
- `m0008_sources` ships with DM-5.

**Performance acceptance (DM-3).**
- A 200,000-row file previews and commits in ≤ 60 s on the development machine. The single write transaction is reported in the UI as "import running", so other writes get `import_running` (409) at once instead of failing as `Busy` (C.10 E3).
- `import_batch_rows` stores entries only for outcomes other than `unchanged`. Unchanged rows are counted in `counts_json`, so log growth follows real changes, not file size.

### I. Recommendation

| Approach | Strengths | Weaknesses |
|---|---|---|
| 1. Manual upload | Works on any host (local or cloud). The admin sees each file before it lands. Simplest security story. | Someone must remember to upload. Human error in picking the file. |
| 2. Automated refresh from a file path | No manual step once set up. Same file every time. | Only works when MPCP runs on the company network with a service account. Excel-saving and lock races. More attack surface (server-side file reads). |
| 3. **Hybrid (recommended)** | One engine, one validation, one key and refresh logic. Manual upload works now. A registered source is only "where the file comes from" on top of the same pipeline. | Slightly more UI. |

**Recommendation: the hybrid, delivered in the order set in H ("Delivery order"): one dataset end-to-end first (DM-0 → DM-1a → DM-3 → DM-4), then master upload (DM-1, DM-2), then manual source refresh (DM-5, on-prem only), then the optional schedule (DM-6).**
- The deciding fact is A.4: the current workbook keeps its data in the Data Model. Until the owner loads the reports to worksheet tables or CSV, neither approach can read anything.
- External sources also need on-premises hosting.
- Building manual upload first delivers value on either host and proves the keys on real files. Source refresh is then a small additional layer.
- **Alternative considered (CEO review): aggregate in Power Query.** One more query would group the records into company × location × CP × month totals, imported through a hardened `perf/import_simple`. That is about 1 week instead of about 8, but it gives up record-level drill-through and record history. The plan keeps the owner's stated row-level direction; the trade-off is shown at the approval gate.
- A direct read-only connection from MPCP to the NAV SQL database would remove Excel from the loop entirely. It is **not** proposed now: it needs a new driver dependency, database credentials and DBA approval. It is a candidate for a later decision.

### Decisions requiring owner approval

| ID | Decision | Recommended default |
|---|---|---|
| OD-DM1 | Hosting for external sources: they only work when MPCP runs on a company-network Windows host | Build sources; enable only on on-prem host; manual upload everywhere |
| OD-DM2 | Report changes | **Decided by owner (14 Nov 2026):** each `Report_*` query adds the C.0 columns (Company, Doc_No, Doc_Line, CP_Ref, Emp_Code, Event_Date, Branch_Code, Sector_Code, Status; optional Raw_Status, FY, Window_From/To), unpivots to one row per CP and loads to a table-only workbook or a CSV. MPCP supplies the M steps |
| OD-DM3 | Who is accountable for each row | **Decided by owner:** the mandatory `Emp_Code` column, paired with `CP_Ref` in the same row |
| OD-DM4 | Classification of raw labels ("C In Transit", "C Pending Dispatch", …) | **Decided by owner:** done in Power Query into `Status` = C / NC / PENDING / EXCLUDED; the original label goes in `Raw_Status`; MPCP rejects any other Status |
| OD-DM5 | How dataset-fed CPs show on dashboards. **Blocks DM-4.** Dashboards count rows (`COUNT(*)`), so a derived month with 480 of 500 records compliant (96 %) counts as one C row, and 470 of 500 (94 %) as one NC row | (a) apply the ≥ 95 % rule that today's additive entries use (`submission_service.py:230`) to the record share (pct_compliant ≥ 95 → C), and show the record-weighted % (Σ compliant ÷ Σ total) next to it for dataset-fed CPs. Fact check (Eng review): today a first entry or a replace instead uses `calc_status(actual_val, target, unit)` (`:36`), which compares an entered actual value with the CP target (lower is better for Days/Hours units). A dataset row has no entered actual value, and each record's Status already applies the CP's own threshold. The owner also confirms what derived rows store in `actual_val`, `target_val` and `unit` (recommended: `actual_val` = pct_compliant, `target_val` = 95, unit `%`); or (b) the owner sets a per-CP threshold. Recommended (a). No existing dashboard formula changes without this approval; T34 shows the owner how a 94 % month renders before DM-4 ships |
| OD-DM6 | Records missing from the latest file (inside the window) | Keep, flag, still counted; deactivation only by explicit dept_admin action |
| OD-DM7 | Dataset-fed CPs reject every manual write: Quick Entry, perf API, legacy perf imports, edit, delete | Yes |
| OD-DM8 | Master uploads restricted to dept_admin (today dept_heads can import MPs/CPs/employees through `mpcp.edit`) | Yes, per "administrator-only master uploads" |
| OD-DM9 | User accounts excluded from bulk import (link only) | Yes |
| OD-DM10 | Add `defusedxml` dependency (hardened XML parsing for openpyxl) | Yes |
| OD-DM11 | Default mode UPSERT; INCREMENTAL deferred until queries keep NAV `timestamp` | Yes |
| OD-DM12 | Retention: after parsing, the original upload is deleted. MPCP keeps a mapped-columns CSV (re-importable with the same definition) plus the original SHA-256, for the last 5 committed batches per dataset, master type or source. Unmapped columns (e.g. drivers' mobile numbers) are never stored. These copies are not part of the DB backups | Yes |
| OD-DM13 | A derived perf row whose counted records drop to zero is removed (audited, before-image kept, restored by Undo); keeping it would lower row-counting dashboards | Yes |
| OD-DM14 | Changes to already-reviewed months (older than the previous month) need an explicit tick before commit | Yes; MPCP does not freeze months automatically. Recommended lag per dataset = its longest compliance threshold in whole months (for example 2 for Custom Clearance, BOE ≤ 45 days), because PENDING records settle within that time (C.10 E14). Held months keep their result until ticked or re-derived (E8) |
| OD-DM15 | Is an ERP migration (NAV 2013 R2 → Business Central or other) planned within 12 months? | Information needed: it decides how much to invest in per-query definitions vs. waiting |
| OD-DM16 | Fix the two existing branch/sector dashboard defects (C.8): By Location always empty; By Sector grouped by `employees.dept` instead of the Sectors master | Yes, as a separate small patch with its own tests before DM-4, because the dataset branch and sector views depend on them. Existing branch and sector numbers will change (from empty or department-based to master-based) |
| OD-DM17 | Branch and segment | **Decided by owner:** supplied as `Branch_Code` and `Sector_Code` columns; MPCP validates them against Locations and Sectors |
| OD-DM18 | A row whose `Emp_Code` is not an owner of `CP_Ref` on `Event_Date` in MPCP | Reject the row with the reason, so MPCP's MP/CP assignments stay the authority. Alternative: accept with a warning |

**Decided by the owner on 2026-11-15 (gate reply `rec`):** OD-DM5 (a), OD-DM14 (a, lag per dataset), OD-DM16 (a, separate patch before DM-4) and OD-DM18 (a, reject), together with every other recommended default above. OD-DM2, OD-DM3, OD-DM4 and OD-DM17 were decided on 14 Nov 2026. OD-DM15 (ERP migration) is still information needed. The rest can be decided when their phase starts.

**Nothing in Phase 2 (development) starts until the owner approves this plan and these decisions.**

**Phase 2 progress (branch `fix/phase-0-1`, not pushed).** DM-0 `9e845da` (probe, M steps, sample definition). DM-1a `a4ff3a6` (R5 fixes, one transaction per legacy import). OD-DM16 `2ab1a36` (By Location / By Sector read the masters). DM-3 `36464e9` (import engine, dataset records, m0005/m0006, Dataset Setup, Performance Datasets, Import History, `tools/import_file.py`). DM-4 (derivation into perf with the OD-DM5 (a) rule, `perf.source`, m0007, manual-row conflicts, held reviewed months, dataset-fed guard on every perf writer, FULL REPLACEMENT with backup, View records, ownership back-dating). T36 measured: 200,000 rows preview 11.7 s + commit 18.5 s, dashboard read during commit 0.6 s. Open: the DM-0 gate on a real export; an owner demo of the new screens (not yet clicked through in a browser); AD dates without the BS date in brackets; DM-1 (Master Upload on the engine for employees, locations, sectors, role templates, MPs, CPs, departments and lookups; the three old upload routes are thin wrappers; masters.import capability, OD-DM8; templates; sensitive-change ticks; master undo with E27) done. DM-2 (ownership and employee-link uploads with Valid_From back-dating and Primary; primary-owner action) done. DM-5 and DM-6 not started (on-prem only, OD-DM1).


<!-- autoplan-accepted:ceo -->
- One import engine serves master imports, dataset imports and source refreshes. The five import routes (`employees/import`, `mps/import_excel`, `cps/import_excel`, `perf/import`, `perf/import_simple`) keep their URLs and `_import_summary` response shape as wrappers. The Creator parser only adopts the hardened reader. Verify: existing 87 tests plus T6/T7/T9/T12/T13/T17.
- `tools/probe_dataset.py` is a read-only probe (E2) reporting duplicate keys and distinct compliance values, and writing nothing. Verify: T27, DB hashes unchanged.
- Every commit runs a reconciliation check inside its transaction (E3): file rows (entries with a `row_no`) equal new + updated + unchanged + reactivated + skipped + rejected, and for every (emp, CP, period) key the batch derived, the counted records equal the derived `perf.total`. Manual-row conflicts and locked-FY keys are excluded and listed. A mismatch fails and rolls back. Verify: T25.
- Derivation writes through `_upsert_perf`, a transaction-free helper extracted from `write_result`, inside the batch transaction. `write_result` behaviour is unchanged. Verify: T12 (DB hash unchanged after an injected fault) and the existing perf tests.
- Counting: total = C + NC, and compliant = C. Pending, excluded and unattributed records are not counted. No derived row is created for a zero-count key, and a derived row that drops to zero is removed (audited, restorable by Undo). Verify: T1, T4, T31.
- Attribution handles live data: the only owner if there is one, else the primary owner. The set-primary-owner action and `Valid_From` ship with DM-4, and the owner names the primaries before derivation runs on real data. Verify: T28.
- One guard (`assert_not_dataset_fed`) blocks every non-derivation write to dataset-fed CPs and derived rows. Verify: T30.
- Deactivated keys can return through an explicit `reactivated` preview outcome. Verify: T29.
- One migration per phase (m0005..m0008). Retention keeps mapped-columns CSVs only. A CP has at most one active dataset. The capability/route table governs `POLICY`. Verify: T21, T33.
- The legacy routes keep today's semantics, including `import_simple` same-month rows. DM-1 adds atomicity and history; DM-4 adds the guard and `source='import'`. Verify: T32, T30.
- Staff and management_viewer cannot read import history, row outcomes, or the missing/unattributed lists. Verify: T21.
- Manual-row conflicts are resolved by **Keep manual** or **Replace with derived** (`datasets.manage`, audited). A replacing dataset adopts old `dataset:*` rows. Verify: T23.
- Ownership imports write the legacy owner tables and call `reconcile` in the batch transaction. They support `Valid_From` back-dating and `Primary`; DM-2 adds the set-primary-owner action. Verify: T17, T28.
- `import_batch_rows` has a surrogate key, a nullable `row_no` and an `entity` column. Snapshot datasets are not in this plan. Tables are read by parsing `xl/tables/*.xml`. The size cap applies to the parts read. Verify: T19, T25, T27.
- Attribution is stored per (record, CP) in `ds_record_compliance.emp_id`. It is evaluated at event_date from `cp_assignments`. Unattributed pairs are listed, not counted, and do not block the commit. Verify: T1, T10.
- Commits: rejected rows are skipped and the rest commits. Duplicates block. Each commit re-classifies every row against the current DB and aborts with `preview_stale` on any difference. Previewed batches expire after 24 h. Verify: T6, T13.
- Undo: a dataset undo deactivates the records the batch created (never deletes them), reverses reactivations and missing flags, and recomputes perf. A master undo deactivates inserts by each table's flag (sector inserts cannot be undone), restores fields with a version snapshot, and reverts owners through the legacy tables plus `reconcile`. A later batch or any later edit to an entity the batch wrote blocks it. Verify: T16.
- File limits: 20 MB across the parts actually read (whole upload ≤ the 55 MB request cap), 200,000 rows, per-part limits. `xl/model/` and `customXml/` are never read. Verify: T19.
- Drill-through (E7): each derived perf row's "View records" lists every record behind it with a `counted` flag. The counted subset equals `perf.total`. Staff get 403 for another employee's row. Verify: T26.
- Window-scoped missing detection: records outside the file's coverage window are never flagged. Verify: T8.
- CEO review: the delivery order is DM-0 (one dataset, hard probe gate) → DM-1a patch (R5 fixes, atomic legacy perf imports) → DM-3 → DM-4 → DM-1 → DM-2 → DM-5 (only if on-prem) → DM-6. Verify: each phase's acceptance row.
- OD-DM5 dashboard weighting and OD-DM14 reviewed-month changes are blocking owner decisions; reviewed-month changes need a tick. Verify: T34, T35.
- The attribution rule is chosen per dataset (location / emp_code / cp_owner). Verify: T28.
- A 200k-row file commits in ≤ 60 s; batch rows are stored only for non-unchanged outcomes. Verify: T36.
<!-- /autoplan-accepted:ceo -->

<!-- autoplan-accepted:design -->
- F.7 is the binding UI specification:
  - mode chosen before preview;
  - preview order: Blocks commit, Needs your decision, Effect on results, counts, paginated rows;
  - Send for review hand-off (`awaiting_review`, expiry paused up to 7 days, admin badge);
  - Needs attention strip (Missing, Rejected rows to fix in the report, Conflicts, Held months, Awaiting review);
  - `import_running` (409) for other writers during a commit;
  - decisions persist across re-preview;
  - Dataset Setup wizard in its own sub-tab;
  - the Data Model-only message and the empty states;
  - result panel with score impact and Undo;
  - OD-DM5 labels;
  - AD dates with BS in brackets;
  - the outcome label table;
  - template layout and header detection;
  - the primary-owner star;
  - drill-through columns and footer;
  - accessibility rules;
  - sub-tab visibility by capability;
  - responsive behaviour.

  Verify: T34, T37, T38, T39, T40 and the listed browser checks.
- `showImportResults` stays only for the legacy routes, with a formula-safe CSV. `confirmDestructive` gains `reasonRequired` and `backupText`. Verify: T18.
- External Sources is visible to `perf.import` holders for refresh; management actions need `sources.manage`. Verify: T21.
- Owner decision (14 Nov 2026), C.0: the report supplies `Emp_Code`, `CP_Ref`, `Branch_Code`, `Sector_Code`, `Status` and the other standard columns, and MPCP validates them. This **supersedes** the CEO-phase obligations on per-dataset attribution rules, primary owners for attribution, `ds_record_compliance.emp_id` and classification maps. Each record now carries one CP, employee and status (`ds_records.cp_id/emp_id/status`). Verify: T11, T27, T28, T41.
<!-- /autoplan-accepted:design -->

<!-- autoplan-accepted:dx -->
- C.9 is the binding interface contract:
  - the probe runs before DM-3 from a definition file, read-only, with exit codes 0/3/1/2 (DM-0 gate);
  - `docs/datasets/stpl_gdr.json` and `docs/powerquery/Report_STPL_GDR.m` ship with DM-0;
  - tools are invoked as `python tools/<name>.py`;
  - `tools/import_file.py` with `--commit-if-clean`;
  - `refresh_source` exit codes per status (CAP4 fix);
  - one set of status enums;
  - the kind slugs;
  - pagination parameters;
  - rejected-row reason codes with a fix column;
  - the new error codes with fix, side effects and request id; idempotent commit;
  - limits configurable through `MPCP_*` env vars;
  - the per-dataset `owner_check: reject|warn`;
  - operator docs `docs/datasets.md` (DM-3) and `docs/sources.md` (DM-5).

  Verify: T27, T42, T43.
- The route table gains repreview, decisions, submit_review, pending-review count, record deactivation (`/records/deactivate`, separate from dataset deactivation), held-month re-derive, conflict release, the CSV downloads and the DM-4 ownership back-dating route. Each gets a `POLICY` entry. Verify: T21.
- The H table follows the delivery order: `m0005` and `m0006` with DM-3; DM-1 depends on DM-3. Verify: T33.
- **Superseded earlier obligations (C.0 / C.9 win; do not build the old forms):**
  - CEO "Attribution handles live data: the only owner … else the primary owner";
  - CEO "Attribution is stored per (record, CP) in `ds_record_compliance.emp_id` … Unattributed pairs";
  - CEO "The attribution rule is chosen per dataset";
  - CEO probe "distinct compliance values";
  - Design "Dataset Setup wizard" (it is a form, F.7 item 7);
  - the error code `unknown_compliance_value` (now `invalid_status`).
<!-- /autoplan-accepted:dx -->

<!-- autoplan-accepted:eng -->
- C.10 is the binding engineering contract. Where other sections differ, C.10 wins.
  - **Locking (E1-E5):**
    - classification and lookups run before `BEGIN IMMEDIATE`;
    - the import connection uses a large cache and `temp_store=MEMORY`; WAL stays off;
    - master.db writes come last before COMMIT;
    - a `committing` marker in the department DB serves the app and the CLI tools alike, with stale-marker recovery;
    - a double commit returns `import_running`, then the stored result;
    - `awaiting_review` is committable.

    Verify: T36, T44, T45, T43.
  - **Correctness on refresh data (E6-E15):**
    - the stale basis and outcome digest;
    - a moved record re-derives its old and new keys, and is rejected if either period is in a locked FY;
    - held reviewed months and Keep-manual keys apply record changes but hold the perf result, are excluded from reconciliation and get their own drill-through footer;
    - canonical JSON-array keys and hashes;
    - former staff and closed CPs are accepted with a warning while owner-on-date still applies;
    - one definition of "clean";
    - ISO dates only;
    - the truncated-file guard;
    - a per-dataset reviewed-month lag (as an OD-DM14 recommendation);
    - `source` flips to manual on hand edits, and a successor dataset adopts only unedited rows.

    Verify: T46-T51, T25, T47.
  - **Structure (E16-E20):**
    - kind adapters under an engine that owns the batch lifecycle;
    - a structural test listing every perf writer;
    - whole-FY deletes guarded (`_whole_fy_delete`);
    - new tables `ds_cp_links`, `import_decisions`, `ds_conflicts`, `ds_held` and `perf_datasets.is_current`;
    - ownership edits touch both `cp_owners` and `emp_cps`; co-owners allowed; one primary per CP.

    Verify: T52, T30, T33, T53.
  - **Performance and security (E21-E26):**
    - `update_cache` once per FY;
    - a grouped derivation query;
    - at most 2 parse slots;
    - `defusedxml` for MPCP's own XML parsing and streamed size counting;
    - Windows junction/ADS/final-path checks;
    - read scope by batch kind;
    - CSV prefixes for `= + - @` tab CR on string cells.

    Verify: T36, T19, T20, T21, T18.
  - **Smaller items (E27-E30):**
    - master undo respects later references;
    - transition-only missing logging;
    - bulk conflict resolution;
    - `_upsert_perf`/`check_write` extracted in DM-1a;
    - `_cli` exit-code helpers 2 and 3.

    Verify: T16, T23, T42, T32.
- Migrations: `m0006` adds `ds_cp_links` and `import_decisions`; `m0007` adds `ds_conflicts` and `ds_held`. The sector and role indexes use `COLLATE NOCASE` after a case-insensitive precheck. Verify: T24, T33, T54.
- **Narrowed or superseded earlier obligations (C.0 / C.10 win; do not build the old forms):**
  - CEO counting bullet and staff-visibility bullet: there are no "unattributed" records or lists after C.0. Records are counted or not counted by Status only.
  - CEO reconciliation bullet: Keep-manual keys and held reviewed months are excluded as well (E8).
  - CEO conflict bullet "A replacing dataset adopts old `dataset:*` rows": only unedited rows are adopted (E15).
  - CEO commit bullet "re-classifies every row": this runs against preloaded maps, and the stale check also compares the E6 basis.
  - DX "Clean" for `import_file`, and D.3 auto-commit: one definition (E11).
- OD-DM5 now states both of today's status rules (`calc_status` at `submission_service.py:36`, the ≥ 95 % additive rule at `:230`). It also asks the owner what derived rows store in `actual_val`, `target_val` and `unit`. No scoring rule changes without the owner. Verify: T34.
<!-- /autoplan-accepted:eng -->
## Review record

<!-- autoplan-baseline-edits:eng {"sourceSha256":"c6fd2e07beae506153b8976850967e867fbdddaf814c5f9e850e03934bb3af04","replacements":[{"oldText":"### D. External file source design","newText":"**C.10 Engineering requirements (Eng review).** Where other sections differ, this section wins. Each item names the finding it fixes (E = this review; code facts were read from the repository).\n\n**Locking and concurrency.**\n- **E1. Commits must not block readers.** Today's databases use the rollback journal (`journal_mode=delete`, read-only check of `data/logistics.db` and `data/master.db`). The page cache is 2 MB, and `database/runner.py` refuses WAL. A large write transaction spills the cache and takes the EXCLUSIVE lock in the middle of the commit, which blocks every reader (dashboards) until it ends. Therefore:\n  - parsing, canonicalising, hashing and the first classification run **before** `BEGIN IMMEDIATE`, with every lookup preloaded into memory maps: employees, owners on date, branches, sectors, and the dataset's `record_key → (row_hash, status, period, emp)`;\n  - inside the transaction run only the stale re-check (E6) and the prepared writes;\n  - the import connection sets `PRAGMA cache_size = -<MPCP_IMPORT_CACHE_MB × 1024>` (default 256 MB) and `temp_store = MEMORY`, so the transaction does not spill before COMMIT;\n  - WAL stays off. It would need runner and backup changes, and it would lose the atomic dept + master commit that audit logging relies on.\n  - Verify: T36 (a dashboard GET and a login during a 200k commit each return in < 1 s, with no `Busy`).\n- **E2. Keep master.db locked for milliseconds only.** Every login writes `users` in master.db (`app.py:3901-3909`). Batch tables for dataset and department-master kinds stay in the department DB. Writes to the attached master DB (`audit_log`, departments/lookups batches) are the last statements before COMMIT, so one department's import never makes logins or other departments fail. Verify: T36.\n- **E3. One cross-process \"import running\" marker.** `tools/import_file.py` and `tools/refresh_source.py` run as separate processes while the app is running. Unlike `migrate.py`/`restore.py`, they do **not** refuse when `_cli.app_running()` is true. The marker lives in the department DB:\n  - Commit starts with a short transaction that compare-and-sets `import_batches.status` from `previewed`/`awaiting_review` to `committing`, setting `committing_pid`, `committing_host` and `committing_started_at`. If no row changes, the batch is not committable.\n  - `before_request` refuses every write to that department with `import_running` (409, `Retry-After: 30`, batch link, starter and start time) while a `committing` batch exists. This check is one indexed read.\n  - A `committing` row whose process is gone, or which is older than `MPCP_COMMIT_STALE_MINUTES` (15), is marked `failed` (reason `commit_interrupted`) at app start and by the next commit. A rolled-back transaction has written nothing, so this is safe.\n  - Verify: T44.\n- **E4. A double commit returns the same result.** A second commit of the same batch during the first gets `import_running`; after the first ends, it gets the stored result. Verify: T45.\n- **E5. Committable statuses.** Commit accepts `previewed` and `awaiting_review`; any other status gets `batch_not_committable`. The C.9 status enum gains `committing`.\n\n**Classification and state.**\n- **E6. The stale-preview re-check covers more than row outcomes.** The batch stores `basis_json` at preview:\n  - the dataset definition version and its CP links;\n  - the FY lock state of every touched FY;\n  - a hash of the ownership rows used;\n  - `outcome_digest`, the SHA-256 of the per-row outcome vector, because unchanged rows are not stored row by row.\n\n  At commit, any difference gives `preview_stale` and says which part changed.\n- **E7. A moved record re-derives both of its keys.** A refresh can change a record's `Emp_Code` or `Event_Date`, so its (employee, CP, month) key or its FY can change.\n  - The derivation key set is the union of the **old and new** keys of every updated, deactivated, reactivated or undone record.\n  - An update is rejected (`fy_locked`) when the old or the new period is in a locked FY.\n  - Verify: T46.\n- **E8. Held reviewed months and Keep-manual keys.**\n  - A record change in a held reviewed month (OD-DM14 not ticked) is applied to `ds_records`, which always mirror the latest accepted file. The key's `perf` row is **not** re-derived. The key goes into `ds_held` until **Re-derive now** or a later ticked batch.\n  - Keep-manual keys (`ds_conflicts.state='keep_manual'`) are treated the same way.\n  - Both kinds of key are excluded from the T25 equality check and listed.\n  - The drill-through footer for such a key reads \"Held: result from batch X; N record changes not yet applied\" instead of \"Counted = result total\".\n  - Verify: T47.\n- **E9. Canonical keys and hashes.**\n  - Before keying and hashing: values are trimmed and NFC-normalised; `Company` and `CP_Ref` are upper-cased; integer-valued numbers become integer strings (`10000.0` → `10000`); dates become ISO `YYYY-MM-DD`.\n  - The record key is the JSON array `[Company, Doc_No, Doc_Line, CP_Ref]`, so separators cannot collide.\n  - `row_hash` hashes the same canonical form.\n  - Verify: T48 (the same data as xlsx, then as CSV, is all `unchanged`).\n- **E10. History of people and CPs who have since left or closed.**\n  - `Emp_Code` must resolve to an employee of the department (soft-deleted rows included) who owned `CP_Ref` on `Event_Date` in `cp_assignments`. If more than one row matches, the row is rejected as `ambiguous_emp`.\n  - An employee inactive today, or a CP closed today, is a **warning**. A CP that is deleted or not linked to the dataset is rejected.\n  - A transferred employee's records stay with the `emp_id` that owned the CP on that date.\n  - Verify: T49.\n- **E11. One definition of \"clean\"** (used by `import_file --commit-if-clean`, D.3 and DM-6):\n  - zero rejected rows;\n  - no structure change;\n  - not FULL REPLACEMENT;\n  - no open decision other than held reviewed months, which stay held under E8;\n  - the E13 drop check passes.\n- **E12. Dates.**\n  - Accepted forms: Excel date cells and ISO `YYYY-MM-DD` text. Other text dates are rejected (`date_format`) unless the dataset definition sets `date_format`.\n  - A time part is dropped. Dates are taken as Nepal local time, as the report produces them.\n  - The supplied M steps emit ISO.\n- **E13. Guard against an empty or truncated file.**\n  - `needs_review` (a decision for a `datasets.manage` holder) when the file's row count in the coverage window drops by more than `MPCP_DROP_REVIEW_PCT` (20 %) against the last committed batch for the same window.\n  - Rejected (`window_inconsistent`) when `Window_From`/`Window_To` differ between rows.\n  - A warning when the file's `Event_Date` span covers less than half of the window.\n  - Verify: T50.\n- **E14. Reviewed-month lag per dataset.** A dataset definition can set `reviewed_month_lag` (`MPCP_REVIEWED_MONTH_LAG` is only the default). The recommended value is the dataset's longest compliance threshold rounded up to whole months, for example 2 for Custom Clearance (BOE ≤ 45 days). This is presented under OD-DM14 and is not a new scoring rule.\n- **E15. `source` follows the last writer.**\n  - Any non-derivation write to a `perf` row sets `source='manual'`. This includes edits made after a dataset is deactivated.\n  - Adoption by a new dataset (C.7) takes only rows whose `source` is still `dataset:*`.\n  - Derivation counts only records of the dataset currently linked to the CP (`ds_cp_links`), so old and new datasets never double-count during a hand-over.\n  - Verify: T51.\n\n**Structure.**\n- **E16. Engine owns the batch; kinds own their tables.**\n  - `import_engine` owns the batch lifecycle: limits, read, status, TTL, the E3 marker, the stale check, reconciliation, audit, undo bookkeeping.\n  - Each kind is an adapter with four calls: `parse_row`, `classify(conn, rows, maps)`, `apply(conn, plan)` and `undo(conn, batch)`. The master adapters live in `master_import.py`, the dataset adapter in `dataset_service.py`.\n  - This replaces a stage-by-stage pipeline in which every stage knew every table.\n- **E17. One list of perf writers.** A structural test scans `app.py` and `services/` for `INSERT`/`UPDATE`/`DELETE` on `perf`. It fails when a write site is not in the guarded allowlist. That list is `_upsert_perf`, `PUT`/`DELETE /api/perf/<pid>`, `/api/perf/bulk_delete`, `_whole_fy_delete` and derivation. A new writer therefore cannot skip `assert_not_dataset_fed`. Verify: T52.\n- **E18. Whole-FY deletes are guarded too.** `/api/perf/bulk_delete_fy`, `POST /api/cache/<fy>/clear` and `DELETE /api/cache/<fy>` all call `_whole_fy_delete` (`app.py:1279`), so they come under the C.7 guard. A bulk or whole-FY delete that would touch a guarded row is refused as a whole with `dataset_fed_cp`, listing the datasets. Verify: T30.\n- **E19. Schema for promised state** (C.7, F.7.4, F.7.6):\n  - `ds_cp_links(cp_id PRIMARY KEY, dataset_id)`. The guard reads it with one indexed lookup per write, and its primary key enforces `cp_already_linked`.\n  - `import_decisions(batch_id, record_key, kind, value_json, reason, decided_by, decided_at, basis_hash)`. A changed `basis_hash` marks the decision **re-check needed**.\n  - `ds_conflicts(id, cp_id, emp_id, period_key, perf_id, state, resolved_by, resolved_at, reason)`, with state `open` | `keep_manual` | `replaced` | `released`.\n  - `ds_held(dataset_id, emp_id, cp_id, period_key, since_batch)`.\n  - `perf_datasets.is_current`, with a partial unique index so that only one version per code is current.\n- **E20. Ownership rules.**\n  - Owner removal and replace-owners edit **both** legacy tables that `reconcile` reads (`cp_owners` and `emp_cps`, `assignment_service.py:22-25`).\n  - \"No overlapping owner\" for back-dating means no overlapping interval for the same (CP, employee) pair; co-owners are allowed.\n  - At most one `is_primary` per CP.\n  - Verify: T53.\n\n**Performance.**\n- **E21. Derivation cost.** `update_cache()` runs `COUNT(*)` per call (`submission_service.py:74`), so it stays out of `_upsert_perf`. `write_result` still calls it, and derivation calls it once per touched FY. Derivation computes every touched key with one grouped query on `ix_ds_records_cp`.\n- **E22. Parse memory.** openpyxl loads sharedStrings fully, even in read-only mode. At most `MPCP_IMPORT_PARSE_SLOTS` (2) parses run at once; others wait with \"queued\". Verify: T36.\n\n**Security.**\n- **E23. Hardened xlsx reading.**\n  - Every XML part MPCP parses itself (`workbook.xml`, rels, `xl/tables/*.xml`) uses `defusedxml` (OD-DM10).\n  - A table maps to its sheet through `workbook.xml`, the workbook rels and the sheet rels.\n  - Uncompressed limits are enforced by counting decompressed bytes while streaming, never from the zip header sizes.\n  - The legacy CSV routes get the same row cap.\n- **E24. Windows path checks for sources.**\n  - Junctions and reparse points are resolved, as well as symlinks.\n  - Case, `\\\\?\\` and UNC forms are normalised.\n  - Alternate data streams (`:` after the drive) are rejected.\n  - After opening, the handle's final path (`GetFinalPathNameByHandle`) is re-checked against `MPCP_SOURCE_ROOTS`.\n  - The process account name in `source_unavailable` is shown only to master_admin.\n  - Verify: T20.\n- **E25. Read scope by kind.**\n  - `GET /api/imports` and `/api/imports/<batch>`: dataset batches need `perf.import`, department-master batches need `masters.import`, departments/lookups batches need `masters.manage`.\n  - Undo of a departments/lookups batch needs `masters.manage`.\n  - Verify: T21.\n- **E26. Formula-safe CSV.** In every export, a string cell starting with `=`, `+`, `-`, `@`, tab or CR is prefixed with `'`. Numbers are never altered. Verify: T18.\n\n**Smaller items.**\n- **E27.** Master undo also refuses when a row inserted by the batch has since gained references (the `_KINDS` soft-delete rules), for example perf rows or assignments for an inserted employee. Sector inserts stay `undo_not_supported`. The Undo dialog notes that with a rolling-window refresh, usually only the latest batch can be undone.\n- **E28.** Missing-flag logging records only transitions into or out of `missing`, so `import_batch_rows` does not grow with the stale set.\n- **E29.** The first import onto CPs with historical manual rows offers a bulk **Keep manual** / **Replace with derived** for all conflicts of the batch (`POST /api/datasets/conflicts/resolve_bulk`, `datasets.manage`, audited). Verify: T23.\n- **E30.** `_upsert_perf` and `check_write` are extracted in DM-1a, where the atomic legacy perf imports first need them. Those imports become all-or-nothing per file, and their route help says so. `tools/_cli.py` gains exit-code helpers for 2 (usage) and 3 (`needs_review`). Verify: T42.\n\n### D. External file source design"},{"oldText":"| `CP_Ref` | yes | the Checking Point this row measures | an active CP linked to this dataset |","newText":"| `CP_Ref` | yes | the Checking Point this row measures | a CP linked to this dataset and not deleted; a CP closed today is a warning (C.10 E10) |"},{"oldText":"| `Emp_Code` | yes | the employee accountable for this row | an active employee of this department, and an owner of `CP_Ref` on `Event_Date` according to `cp_assignments` (OD-DM18) |","newText":"| `Emp_Code` | yes | the employee accountable for this row | an employee of this department (current or former) who owned `CP_Ref` on `Event_Date` according to `cp_assignments` (OD-DM18); inactive today is a warning (C.10 E10) |"},{"oldText":"| Employee | `Emp_Code` | an active employee of the department, and an owner of `CP_Ref` on `Event_Date` | row rejected with the reason (OD-DM18) |","newText":"| Employee | `Emp_Code` | an employee of the department (current or former) who owned `CP_Ref` on `Event_Date` (C.10 E10) | row rejected with the reason (OD-DM18); inactive today is a warning |"},{"oldText":"| Checking Point | `CP_Ref` | an active CP linked to this dataset | row rejected |","newText":"| Checking Point | `CP_Ref` | a CP linked to this dataset and not deleted | row rejected; closed today is a warning |"},{"oldText":"- required mapped columns present (header signature compared with the definition; a renamed or missing column fails the file, with an expected/found diff);","newText":"- the C.0 columns present (header compared with the standard; a renamed or missing column fails the file as `structure_changed`, with an expected/found diff);"},{"oldText":"- for `event` datasets, `event_date` must map to the column that the source query filters its window on (A.4 table), otherwise window-scoped missing detection is wrong. The preview warns about records dated outside the window;","newText":"- `Event_Date` must be the date the source query filters its window on (C.3), otherwise window-scoped missing detection is wrong. The preview warns about records dated outside the window;"},{"oldText":"- dates parse (Excel serials, ISO, `dd/mm/yyyy`; the NAV `1753-01-01` sentinel counts as empty);","newText":"- dates parse (Excel date cells or ISO `YYYY-MM-DD` text, C.10 E12; the NAV `1753-01-01` sentinel counts as empty);"},{"oldText":"- the CP ref exists and is active;","newText":"- the CP ref exists, is linked to this dataset and is not deleted (C.10 E10);"},{"oldText":"  - It runs in `_upsert_perf` (skipped only for derivation), in `PUT`/`DELETE /api/perf/<pid>` and in `/api/perf/bulk_delete`.","newText":"  - It runs in `_upsert_perf` (skipped only for derivation), in `PUT`/`DELETE /api/perf/<pid>`, in `/api/perf/bulk_delete` and in `_whole_fy_delete` (`/api/perf/bulk_delete_fy`, `POST /api/cache/<fy>/clear`, `DELETE /api/cache/<fy>`; C.10 E18)."},{"oldText":"- **Hand-over between datasets**: derivation adopts any `dataset:*` row on a CP that its dataset now feeds, for example when a new dataset code replaces an old one.","newText":"- **Hand-over between datasets**: derivation adopts a `dataset:*` row on a CP that its dataset now feeds, for example when a new dataset code replaces an old one, but only while the row is unedited (C.10 E15)."},{"oldText":"It runs the same engine as the UI, for DM-0 trials, tests and recovery. \"Clean\" means:\n- zero rejected rows;\n- no decisions needed;\n- no structure change;\n- not FULL REPLACEMENT.","newText":"It runs the same engine as the UI, for DM-0 trials, tests and recovery. \"Clean\" has one definition, C.10 E11. Unlike `migrate.py` and `restore.py`, this tool and `refresh_source.py` run while the app is running (C.10 E3)."},{"oldText":"- `import_batches.status`: `previewed`, `awaiting_review`, `committed`, `failed`, `expired`, `rolled_back`.","newText":"- `import_batches.status`: `previewed`, `awaiting_review`, `committing`, `committed`, `failed`, `expired`, `rolled_back`."},{"oldText":"| `batch_not_committable` | commit of a batch in a status other than previewed (names the status) |","newText":"| `batch_not_committable` | commit of a batch in a status other than `previewed` or `awaiting_review` (names the status) |"},{"oldText":"| `import_running` | a write during a commit in that department |","newText":"| `import_running` | a write, or a second commit of the same batch, during a commit in that department, from the app or a CLI process (C.10 E3, E4) |"},{"oldText":"- `MPCP_REVIEWED_MONTH_LAG` = 1 (months; older months need the OD-DM14 tick).","newText":"- `MPCP_REVIEWED_MONTH_LAG` = 1 (months; older months need the OD-DM14 tick; the default for datasets without `reviewed_month_lag`, C.10 E14);\n- `MPCP_COMMIT_STALE_MINUTES` = 15;\n- `MPCP_DROP_REVIEW_PCT` = 20;\n- `MPCP_IMPORT_CACHE_MB` = 256;\n- `MPCP_IMPORT_PARSE_SLOTS` = 2."},{"oldText":"- `m0006_datasets` (DM-3): `perf_datasets`, `ds_records`, `ds_record_history`.","newText":"- `m0006_datasets` (DM-3): `perf_datasets`, `ds_records`, `ds_record_history`, `ds_cp_links`, `import_decisions`."},{"oldText":"- `m0007_perf_source` (DM-4): `perf.source`.","newText":"- `m0007_perf_source` (DM-4): `perf.source`, `ds_conflicts`, `ds_held`."},{"oldText":"  id TEXT PRIMARY KEY, kind TEXT NOT NULL,             -- 'master:<type>' | 'dataset:<code>'","newText":"  id TEXT PRIMARY KEY, kind TEXT NOT NULL,             -- C.9 kind slug, e.g. 'employees' | 'dataset/<code>'"},{"oldText":"  status TEXT NOT NULL,                                 -- previewed|committed|failed|expired|rolled_back","newText":"  status TEXT NOT NULL,                                 -- C.9 enum: previewed|awaiting_review|committing|committed|failed|expired|rolled_back"},{"oldText":"  expires_at TEXT                                       -- previewed batches expire 24 h after preview\n);","newText":"  expires_at TEXT,                                      -- previewed batches expire 24 h after preview\n  committing_pid INTEGER, committing_host TEXT, committing_started_at TEXT,   -- C.10 E3 marker\n  basis_json TEXT, outcome_digest TEXT                  -- C.10 E6 stale check\n);\nCREATE INDEX ix_import_batches_status ON import_batches(status);"},{"oldText":"  active INTEGER DEFAULT 1, change_counter INTEGER DEFAULT 0,","newText":"  active INTEGER DEFAULT 1, is_current INTEGER DEFAULT 0, change_counter INTEGER DEFAULT 0,"},{"oldText":"CREATE UNIQUE INDEX ux_perf_datasets_code ON perf_datasets(code, version);","newText":"CREATE UNIQUE INDEX ux_perf_datasets_code ON perf_datasets(code, version);\nCREATE UNIQUE INDEX ux_perf_datasets_current ON perf_datasets(code) WHERE is_current = 1;"},{"oldText":"CREATE TABLE ext_sources(","newText":"CREATE TABLE ds_cp_links(cp_id TEXT PRIMARY KEY, dataset_id TEXT NOT NULL);      -- one active dataset per CP\nCREATE TABLE import_decisions(\n  batch_id TEXT NOT NULL, record_key TEXT NOT NULL, kind TEXT NOT NULL,\n  value_json TEXT, reason TEXT, decided_by TEXT, decided_at TEXT, basis_hash TEXT,\n  PRIMARY KEY(batch_id, record_key, kind)\n);\nCREATE TABLE ds_conflicts(                                 -- m0007\n  id TEXT PRIMARY KEY, cp_id TEXT NOT NULL, emp_id TEXT NOT NULL, period_key TEXT NOT NULL,\n  perf_id TEXT, state TEXT NOT NULL,                       -- open|keep_manual|replaced|released\n  resolved_by TEXT, resolved_at TEXT, reason TEXT, UNIQUE(cp_id, emp_id, period_key)\n);\nCREATE TABLE ds_held(                                      -- m0007\n  dataset_id TEXT NOT NULL, emp_id TEXT NOT NULL, cp_id TEXT NOT NULL, period_key TEXT NOT NULL,\n  since_batch TEXT NOT NULL, PRIMARY KEY(dataset_id, emp_id, cp_id, period_key)\n);\nCREATE TABLE ext_sources("},{"oldText":"CREATE UNIQUE INDEX ux_sectors_code ON sectors(code);   -- after duplicate precheck (none today)","newText":"CREATE UNIQUE INDEX ux_sectors_code ON sectors(code COLLATE NOCASE);   -- after a case-insensitive duplicate precheck (none today)"},{"oldText":"CREATE UNIQUE INDEX ux_roles_code ON roles(code);       -- after duplicate precheck (none today)","newText":"CREATE UNIQUE INDEX ux_roles_code ON roles(code COLLATE NOCASE);       -- after a case-insensitive duplicate precheck (none today)"},{"oldText":"The list holds every record behind the row, including pending, excluded and unattributed ones.","newText":"The list holds every record behind the row, including pending and excluded ones."},{"oldText":"    - A footer reads \"Counted: 470 = result total 470\".","newText":"    - A footer reads \"Counted: 470 = result total 470\". For a held or Keep-manual key it reads \"Held: result from batch X; N record changes not yet applied\" (C.10 E8)."},{"oldText":"| `/api/imports`, `/api/imports/<batch>` | GET | any of `masters.manage`, `masters.import`, `perf.import` (row outcomes carry before/after values, so staff and management_viewer are excluded) | DM-1 |","newText":"| `/api/imports`, `/api/imports/<batch>` | GET | scoped by kind (C.10 E25): dataset batches `perf.import`; department master batches `masters.import`; departments/lookups `masters.manage` (row outcomes carry before/after values, so staff and management_viewer are excluded) | DM-1 |"},{"oldText":"| `/api/imports/<batch>/undo` | POST | `masters.import` (master batch), `datasets.manage` (dataset batch) | DM-1 / DM-3 |","newText":"| `/api/imports/<batch>/undo` | POST | `masters.import` (department master batch), `masters.manage` (departments/lookups batch), `datasets.manage` (dataset batch) | DM-1 / DM-3 |"},{"oldText":"| `/api/datasets/conflicts`, `/api/datasets/conflicts/<id>/resolve` | GET, POST | `datasets.manage` | DM-4 |","newText":"| `/api/datasets/conflicts`, `/api/datasets/conflicts/<id>/resolve` | GET, POST | `datasets.manage` | DM-4 |\n| `/api/datasets/conflicts/resolve_bulk` | POST | `datasets.manage` (all conflicts of one batch, C.10 E29) | DM-4 |"},{"oldText":"Keys reported as manual-row conflicts or locked-FY rows are excluded from the check and listed.","newText":"Keys reported as manual-row conflicts, Keep-manual keys, held reviewed months (C.10 E8) or locked-FY rows are excluded from the check and listed."},{"oldText":"| T36 | Import performance | A synthetic 200,000-row file previews and commits in ≤ 60 s on the development machine; `import_batch_rows` holds entries only for non-unchanged outcomes. |","newText":"| T36 | Import performance | A synthetic 200,000-row file previews and commits in ≤ 60 s on the development machine; `import_batch_rows` holds entries only for non-unchanged outcomes. During the commit, a dashboard GET in the same department and a login each return in < 1 s with no `Busy` (C.10 E1, E2); a third parallel parse waits as \"queued\" (E22). |"},{"oldText":"| T27 | Probe tool | `python tools/probe_dataset.py FILE --definition docs/datasets/stpl_gdr.json --dept logistics --strict --json` runs before any dataset table exists. It checks the C.0 header and reports duplicates, rejects per reason code and owner-on-date gaps. Exit 0 when clean, 3 with findings, 1 on operational failure, 2 on usage error. It opens the file and the DB read-only and writes nothing (DB hashes unchanged). |","newText":"| T27 | Probe tool | `python tools/probe_dataset.py FILE --definition docs/datasets/stpl_gdr.json --dept logistics --strict --json` runs before any dataset table exists. It checks the C.0 header and reports duplicates, rejects per reason code and owner-on-date gaps. Exit 0 when clean, 3 with findings, 1 on operational failure, 2 on usage error. It opens the file and the DB read-only and writes nothing (DB hashes unchanged). |\n| T44 | Cross-process commit | `tools/import_file.py` commits while the app runs: app writes to that department get `import_running` at once; a `committing` row left by a killed process is marked `failed` (`commit_interrupted`) at the next start, and the DB equals its pre-commit state. |\n| T45 | Double commit | Two commits of the same batch at once: one commits, the other gets `import_running`, then the stored result; never `Busy`. |\n| T46 | Moved record | A refresh moves a record from M03 to M04 and from employee A to B: both old and new (emp, CP, month) rows are re-derived; a move into or out of a locked FY is rejected `fy_locked`. |\n| T47 | Held month | An unticked reviewed-month change updates `ds_records`, leaves that `perf` row unchanged, lists it in `ds_held` and Held months, is excluded from T25, and the drill-through shows the held footer; **Re-derive now** then makes counted = total. |\n| T48 | Canonical keys | The same data uploaded as xlsx and then as CSV (Line No_ `10000.0` vs `\"10000\"`, dates as cells vs text, trailing spaces) gives all `unchanged`; keys `[\"A|1\",\"2\"]` and `[\"A\",\"1|2\"]` differ. |\n| T49 | Former staff | Records of an employee soft-deleted today who owned the CP on `Event_Date` are accepted with a warning; two matching employee rows reject the row `ambiguous_emp`. |\n| T50 | Truncated file | A file with a valid header and 30 % fewer in-window rows than the last batch stops at `needs_review` and is not auto-committed; differing `Window_From` values reject the file `window_inconsistent`. |\n| T51 | Hand edit after dataset deactivation | Editing a `dataset:X` row after X is deactivated sets `source='manual'`; a successor dataset reports it as a conflict instead of adopting it; records of the old dataset are not counted after the hand-over. |\n| T52 | Perf writer list | The structural test fails when a new `INSERT`/`UPDATE`/`DELETE` on `perf` appears outside the guarded allowlist. |\n| T53 | Ownership tables | Removing an owner present only in `emp_cps` closes its assignment after `reconcile`; back-dating is refused only for an overlapping interval of the same (CP, employee); a second primary owner is refused. |\n| T54 | Case-variant keys | `e01` and `E01` in one master file are duplicates; a case-insensitive duplicate in existing sectors/roles aborts the migration with a report. |"},{"oldText":"`import_engine` (read → map → validate → classify → preview → commit → audit), readers with limits,","newText":"`import_engine` (batch lifecycle; kind adapters own their tables, C.10 E16), readers with limits,"},{"oldText":"| CP links, C.0 validation, `_upsert_perf` extraction + derivation, `perf.source`,","newText":"| CP links, C.0 validation, derivation through the `_upsert_perf` extracted in DM-1a, `perf.source`,"},{"oldText":"   - make `perf/import` and `perf/import_simple` atomic per file (one transaction through the extracted `_upsert_perf` + `check_write`).","newText":"   - make `perf/import` and `perf/import_simple` atomic per file (one transaction through `_upsert_perf` + `check_write`, which are extracted here, C.10 E30), with the engine's row and size limits."},{"oldText":"(a) keep today's row rule (pct_compliant ≥ 95 → C) and show the record-weighted % (Σ compliant ÷ Σ total) next to it for dataset-fed CPs;","newText":"(a) apply the ≥ 95 % rule that today's additive entries use (`submission_service.py:230`) to the record share (pct_compliant ≥ 95 → C), and show the record-weighted % (Σ compliant ÷ Σ total) next to it for dataset-fed CPs. Fact check (Eng review): today a first entry or a replace instead uses `calc_status(actual_val, target, unit)` (`:36`), which compares an entered actual value with the CP target (lower is better for Days/Hours units). A dataset row has no entered actual value, and each record's Status already applies the CP's own threshold. The owner also confirms what derived rows store in `actual_val`, `target_val` and `unit` (recommended: `actual_val` = pct_compliant, `target_val` = 95, unit `%`);"},{"oldText":"| Yes; MPCP does not freeze months automatically |","newText":"| Yes; MPCP does not freeze months automatically. Recommended lag per dataset = its longest compliance threshold in whole months (for example 2 for Custom Clearance, BOE ≤ 45 days), because PENDING records settle within that time (C.10 E14). Held months keep their result until ticked or re-derived (E8) |"},{"oldText":"The single write transaction is reported in the UI as \"import running\", so other writes wait instead of failing.","newText":"The single write transaction is reported in the UI as \"import running\", so other writes get `import_running` (409) at once instead of failing as `Busy` (C.10 E3)."},{"oldText":"auto-commits only when there are zero rejected rows, no structure change and no FULL REPLACEMENT. Otherwise it stops at `needs_review`.","newText":"auto-commits only when the batch is clean as defined in C.10 E11. Otherwise it stops at `needs_review`."},{"oldText":"but enforces the CP-active and FY-lock checks","newText":"but enforces the CP-not-deleted (C.10 E10) and FY-lock checks"}]} -->

<!-- autoplan-baseline-edits:dx {"sourceSha256":"b2607019daed3c677963de5d946bf80b2a4fa0c6527fefce2b8bca5bac530370","replacements":[{"oldText":"### D. External file source design","newText":"**C.9 Interfaces, errors and CLI contract (DX review).** Where other sections differ, this section wins.\n\n**Probe (DM-0, runs before any dataset table exists).**\n- Command: `python tools/probe_dataset.py FILE [--sheet S | --table T] --definition docs/datasets/stpl_gdr.json --dept logistics [--strict] [--json]`.\n  - The definition can be given inline instead: `--key Doc_No+Doc_Line --companies STPL --cps LM-GDR-1,LM-GDR-2`.\n  - `--sheet` and `--table` are optional for CSV.\n  - `--dept` opens that department DB **read-only** (`mode=ro`) to resolve employees, owners on date, branches and sectors.\n- Output: row count, duplicate keys with row numbers, min/max `Event_Date`, every rejected value per reason code with counts, and the owner-on-date failures with the earliest `Event_Date` per (`Emp_Code`, `CP_Ref`).\n  - `--json` prints `{\"rows\":N,\"duplicates\":[{\"key\":…,\"rows\":[…]}],\"rejects\":{\"<reason_code>\":{\"<value>\":count}},\"owner_gaps\":[{\"emp\":…,\"cp\":…,\"earliest\":…}]}`.\n- Exit codes:\n  - 0: clean;\n  - 3: duplicates or rejects found, with `--strict`. This is the DM-0 gate;\n  - 1: operational failure (file unreadable, limits exceeded);\n  - 2: usage error.\n- Shipped with DM-0:\n  - `docs/datasets/stpl_gdr.json`: a sample definition;\n  - `docs/powerquery/Report_STPL_GDR.m`: copy-paste M steps that add the C.0 columns and unpivot to one row per CP.\n\n  The Data Model-only message, `structure_changed` and the Expected columns download all link to them.\n\n**CLI invocation style.** All tools are run as `python tools/<name>.py`, like the existing tools. No `python -m`.\n\n**`tools/import_file.py`** (DM-3, taste decision 26): `python tools/import_file.py FILE --dataset CODE --mode upsert [--commit-if-clean] --yes --json`. It runs the same engine as the UI, for DM-0 trials, tests and recovery. \"Clean\" means:\n- zero rejected rows;\n- no decisions needed;\n- no structure change;\n- not FULL REPLACEMENT.\n\nIt uses the same exit codes as `refresh_source`.\n\n**`tools/refresh_source.py` exit codes** (DM-6; this fixes a CAP4 finding: a refresh that imports nothing must not report success):\n\n| Status | Exit code |\n|---|---|\n| `ok`, `no_change` | 0 |\n| `failed`, `unavailable` | 1 |\n| usage error | 2 |\n| `needs_review` | 3 |\n\nEvery run prints `--json` `{status, reason_code, batch_id, counts, fix}` on stdout and the reason on stderr, so Task Scheduler never shows \"success\" for an import that did not happen.\n\n**Status enums (one place).**\n- `import_batches.status`: `previewed`, `awaiting_review`, `committed`, `failed`, `expired`, `rolled_back`.\n- `ext_sources.last_status`: `ok`, `no_change`, `needs_review`, `failed`, `unavailable`, with the reason in a separate `last_reason_code` (for example `source_locked`, `structure_changed`, `access_denied`, `not_found`, `network_path`).\n- Row outcomes: F.7 item 13.\n\n**Kind slugs (path and body alike):** `employees`, `locations`, `sectors`, `roles`, `mps`, `cps`, `ownership`, `emp_links`, `departments`, `lookups`, `dataset/<code>`. `import_batches.kind` stores the same slug.\n\n**Pagination.** Every row list (preview rows, `GET /api/imports/<batch>`, rejected rows, missing records, drill-through) takes `?page=&per_page=100&outcome=&q=`. `per_page` is at most 500.\n\n**Rejected-row reason codes.**\n- The codes, each with a fix:\n  - `missing_key`: fill `Doc_No` / `Doc_Line`;\n  - `company_not_allowed`;\n  - `cp_not_linked`: link the CP in Dataset Setup or correct `CP_Ref`;\n  - `unknown_emp`;\n  - `not_owner_on_date`: correct `Emp_Code`, or back-date the ownership with the route below;\n  - `unknown_branch`, `unknown_sector`: add the code in Locations / Sectors, or correct the report;\n  - `invalid_status`;\n  - `date_out_of_range`;\n  - `fy_locked`: ask a master_admin to unlock the FY, or drop the rows;\n  - `duplicate_key`.\n- The rejected-rows CSV has columns `row_no, record_key, reason_code, value, fix`. It contains only C.0 columns and kept columns.\n- `before_json` and `after_json` likewise hold only stored columns, so unkept columns such as phone numbers never reach logs.\n\n**New error codes** (added to `docs/errors.md` with their fix text; every problem+json body carries `instance` = request id):\n\n| Code | When | Fix / recovery | Side effects |\n|---|---|---|---|\n| `invalid_status` | a row's Status is not C/NC/PENDING/EXCLUDED | correct the report | none (row skipped) |\n| `batch_expired` | commit after the 24 h preview TTL | re-upload the file (its CSV was deleted) | none |\n| `batch_not_committable` | commit of a batch in a status other than previewed (names the status) | open the batch from Import History | none |\n| `decisions_required` | Confirm while decisions are open (lists the decision keys) | tick them, or Send for review | none |\n| `reconciliation_failed` | derived totals disagree inside the commit (`details`: key, counted, perf.total) | report it with the request id; nothing was written | none (rolled back; the batch is then marked `failed` in a separate write) |\n| `import_running` | a write during a commit in that department | wait; `Retry-After: 30`; links the batch | none; the Quick Entry form is kept, as in the existing 401 flow |\n| `source_locked` | the file is still being written after 3 retries | retry after Excel finishes saving | none |\n| `source_unavailable` | not found, access denied or network path | per class, for example \"grant read on `\\\\server\\share` to `<process account>`\" (names the actual process identity) | none |\n| `source_outside_roots` | the path is not under `MPCP_SOURCE_ROOTS` | shows the resolved path and, to master_admin, the configured roots; roots are changed in server config and need a restart | none |\n| `file_too_large` | any limit (names which limit, the actual value, the limit and its env var) | export a table-only workbook or CSV | none |\n| `backup_failed` | the pre-delete backup fails before FULL REPLACEMENT | free disk space and retry | none |\n| `confirm_mismatch` (existing) | the typed confirmation does not match | retype `<CODE> <from>..<to>` | none |\n\n- `unknown_compliance_value` is dropped (C.0 removed classification).\n- `dataset_fed_cp` adds its fix: \"correct the source report and refresh, or deactivate dataset X\".\n- `cp_already_linked` names the other dataset.\n- Commit is idempotent: committing an already-committed batch returns its stored result. A commit runs in one transaction, so its side effects are all or nothing.\n- Unexpected exceptions keep today's behaviour (traceback with request id on stderr, `app.py:346`), and `import_batches.error` stores the request id.\n\n**Configurable limits** (`config.py`, documented defaults):\n- `MPCP_IMPORT_MAX_MB` = 20;\n- `MPCP_IMPORT_MAX_ROWS` = 200000;\n- `MPCP_IMPORT_PART_MAX_MB` = 100;\n- `MPCP_IMPORT_MAX_RATIO` = 100;\n- `MPCP_PREVIEW_TTL_HOURS` = 24;\n- `MPCP_REVIEW_PAUSE_DAYS` = 7;\n- `MPCP_IMPORT_KEEP_BATCHES` = 5;\n- `MPCP_SOURCE_LOCK_RETRIES` = 3;\n- `MPCP_SOURCE_STABLE_SECONDS` = 2;\n- `MPCP_REVIEWED_MONTH_LAG` = 1 (months; older months need the OD-DM14 tick).\n\n**Per-dataset owner check.** A definition field `owner_check: reject | warn` (default `reject`, OD-DM18). Choosing the documented alternative needs no code change.\n\n**Operator docs:**\n- `docs/datasets.md`: standard format, Dataset Setup, probe, first import (DM-3);\n- `docs/sources.md`: service account, UNC paths, `MPCP_SOURCE_ROOTS`, status codes (DM-5);\n- the master template Instructions sheet explains `#CLEAR` and blank-keeps-value.\n\n### D. External file source design"},{"oldText":"| `/api/datasets/<id>/deactivate` | POST | `datasets.manage` | DM-3 |","newText":"| `/api/datasets/<id>/deactivate` | POST | `datasets.manage` (deactivates the **dataset** and releases its CPs) | DM-3 |\n| `/api/datasets/<id>/records/deactivate` | POST | `datasets.manage` (bulk-deactivates missing records, with a reason) | DM-3 |\n| `/api/imports/<batch>/repreview` | POST `{mode}` | same as its preview | DM-3 |\n| `/api/imports/<batch>/decisions` | PUT | `perf.import` for its own batch; reviewed-month, reactivation and conflict decisions need `datasets.manage` | DM-3 |\n| `/api/imports/<batch>/submit_review` | POST | `perf.import` | DM-3 |\n| `/api/imports/pending_review_count` | GET | `datasets.manage` | DM-3 |\n| `/api/imports/<batch>/rejected.csv` | GET | same as `/api/imports/<batch>` | DM-1 |\n| `/api/datasets/<id>/expected_columns.csv` | GET | `perf.import` | DM-3 |\n| `/api/datasets/<id>/held_months/rederive` | POST | `datasets.manage` | DM-4 |\n| `/api/datasets/conflicts/<id>/release` | POST | `datasets.manage` (undoes a Keep manual) | DM-4 |\n| `/api/datasets/records.csv` | GET | same as `/api/datasets/records` | DM-4 |\n| `/api/cps/<id>/owners/<emp_code>/valid_from` | POST | `assign.manage` (audited back-dating, only to a date with no overlapping owner) | DM-4 |"},{"oldText":"Errors use the existing problem+json codes and are shown next to the field or row. New codes go in `docs/errors.md`: `file_too_large`, `file_type`, `structure_changed`, `duplicate_key_in_file`, `unknown_compliance_value`, `preview_stale`, `source_unavailable`, `source_outside_roots`, `batch_undo_blocked`, `undo_not_supported`, `dataset_fed_cp`, `cp_already_linked`.","newText":"Errors use the existing problem+json codes and are shown next to the field or row. New codes and their fix text are listed in C.9 and go in `docs/errors.md`: `file_too_large`, `file_type`, `structure_changed`, `duplicate_key_in_file`, `invalid_status`, `preview_stale`, `batch_expired`, `batch_not_committable`, `decisions_required`, `reconciliation_failed`, `import_running`, `source_locked`, `source_unavailable`, `source_outside_roots`, `batch_undo_blocked`, `undo_not_supported`, `dataset_fed_cp`, `cp_already_linked`, `backup_failed`."},{"oldText":"Windows Task Scheduler runs `python -m tools.refresh_source --source <id> --yes` under the service account.","newText":"Windows Task Scheduler runs `python tools/refresh_source.py --source <id> --yes --json` under the service account (exit codes in C.9)."},{"oldText":"| T27 | Probe tool | `python -m tools.probe_dataset FILE (--sheet S \\| --table T) --dataset CODE` checks the C.0 header, reports row count, duplicate keys (with row numbers), the min/max `Event_Date`, and every `Emp_Code`, `CP_Ref`, `Branch_Code`, `Sector_Code` and `Status` value MPCP would reject, with counts. It opens the file read-only, applies the same file limits, and writes nothing (DB hashes unchanged). |","newText":"| T27 | Probe tool | `python tools/probe_dataset.py FILE --definition docs/datasets/stpl_gdr.json --dept logistics --strict --json` runs before any dataset table exists. It checks the C.0 header and reports duplicates, rejects per reason code and owner-on-date gaps. Exit 0 when clean, 3 with findings, 1 on operational failure, 2 on usage error. It opens the file and the DB read-only and writes nothing (DB hashes unchanged). |"},{"oldText":"| T36 | Import performance | A synthetic 200,000-row file previews and commits in ≤ 60 s on the development machine; `import_batch_rows` holds entries only for non-unchanged outcomes. |","newText":"| T36 | Import performance | A synthetic 200,000-row file previews and commits in ≤ 60 s on the development machine; `import_batch_rows` holds entries only for non-unchanged outcomes. |\n| T42 | Refresh exit codes | `refresh_source.py` exits 0 for ok/no_change, 1 for failed/unavailable, 3 for needs_review, 2 for usage, always with a `--json` status line; `import_file.py --commit-if-clean` exits 3 and commits nothing when any row is rejected. |\n| T43 | Error contract | Each new code returns problem+json with `instance`, its fix text and `details`. A second commit of a committed batch returns the stored result. An expired batch returns `batch_expired`. `import_running` carries `Retry-After`. The rejected-rows CSV has `reason_code` and `fix` columns and no unkept columns. |"},{"oldText":"- company and location codes resolve to `locations.code`;\n","newText":""},{"oldText":"- The coverage window is read from the workbook's `ReportRange` table when present, otherwise entered at upload, and shown in the preview.","newText":"- The coverage window comes from the `Window_From`/`Window_To` columns when present, otherwise from the workbook's `ReportRange` table, otherwise it is entered at upload. It is shown in the preview."},{"oldText":"- A missing or renamed mapped column → `failed: structure_changed`, with expected and found headers.","newText":"- A missing or renamed C.0 column → status `failed`, reason `structure_changed`, with expected and found headers."},{"oldText":"Reordered columns are harmless, because mapping is by header.","newText":"Reordered columns are harmless, because columns are read by header."},{"oldText":"shows headers and the first 20 mapped rows,","newText":"shows headers and the first 20 rows,"},{"oldText":"| **DM-1 Engine + master upload** (human ~2 wk / CC ~1 day) | `import_engine` (read → map → validate → classify → preview → commit → audit), readers with limits, batch tables, Master Upload + Import History sub-tabs. The five import routes become thin wrappers over the engine, so old templates keep working: `employees/import`, `mps/import_excel`, `cps/import_excel`, `perf/import` and `perf/import_simple`. The Creator preview parser (`/api/mpcp/upload_excel`) only adopts the hardened reader. Fix R5 bugs. | new `services/import_engine.py`, `services/import_readers.py`, `services/master_import.py`; `app.py` routes; `index.html` Data Manager; `permission_service.POLICY`; `docs/errors.md` | `m0005_imports`: `import_batches`, `import_batch_rows` (department DBs + master.db), sector/role unique indexes | — | Behaviour change for dept_heads importing MPs/CPs (OD-DM8); old clients posting to old routes | T6, T7, T9, T12, T13, T17–T21, T24, T32 + existing 87 | Every master type previews with correct counts; failed import leaves DB hash unchanged; old routes still return `_import_summary` shape |","newText":"| **DM-1 Engine + master upload** (human ~2 wk / CC ~1 day) | `import_engine` (read → map → validate → classify → preview → commit → audit), readers with limits, batch tables, Master Upload + Import History sub-tabs. The five import routes become thin wrappers over the engine, so old templates keep working: `employees/import`, `mps/import_excel`, `cps/import_excel`, `perf/import` and `perf/import_simple`. The Creator preview parser (`/api/mpcp/upload_excel`) only adopts the hardened reader. Fix R5 bugs. | new `services/import_engine.py`, `services/import_readers.py`, `services/master_import.py`; `app.py` routes; `index.html` Data Manager; `permission_service.POLICY`; `docs/errors.md` | none (engine tables arrive with DM-3, see delivery order) | DM-3 | Behaviour change for dept_heads importing MPs/CPs (OD-DM8); old clients posting to old routes | T6, T7, T9, T12, T13, T17–T21, T24, T32 + existing 87 | Every master type previews with correct counts; failed import leaves DB hash unchanged; old routes still return `_import_summary` shape |"},{"oldText":"| **DM-3 Dataset records** (~2 wk / ~1 day) | `perf_datasets`, `ds_records`, history, UPSERT/INSERT ONLY, coverage window, missing flags, dataset definition UI, undo batch | new `services/dataset_service.py`; routes; UI | `m0006_datasets`: dataset tables | DM-1, DM-0 files | Wrong key choice → false duplicates (caught in preview) | T1–T8, T10, T11, T16, T29, T33 | Re-upload of the same file writes nothing; reordered file unchanged |","newText":"| **DM-3 Dataset records** (~2 wk / ~1 day) | `perf_datasets`, `ds_records`, history, UPSERT/INSERT ONLY, coverage window, missing flags, dataset definition UI, undo batch | new `services/dataset_service.py`; routes; UI | `m0005_imports` + `m0006_datasets` | DM-1a, DM-0 files (builds the engine core, readers, batch tables, Import History and `tools/import_file.py`) | Wrong key choice → false duplicates (caught in preview) | T1–T8, T10, T11, T16, T29, T33 | Re-upload of the same file writes nothing; reordered file unchanged |"},{"oldText":"6. **DM-2**: relationship masters and the set-primary-owner action. `Valid_From` back-dating of ownership ships with DM-4, because the owner-on-date check (C.0) needs it.","newText":"6. **DM-2**: relationship masters, ownership import with `Valid_From`, and the set-primary-owner action. DM-4 already ships a single audited back-dating route (`POST /api/cps/<id>/owners/<emp_code>/valid_from`), linked from the `not_owner_on_date` rejected-rows group, because the owner-on-date check (C.0) needs it before DM-2."}]} -->

<!-- autoplan-baseline-edits:design {"sourceSha256":"a522a81dea23c8f927d971ccf695b12138b5414b7e971dedd4cce5c7df81e430","replacements":[{"oldText":"   - choose a mode: UPSERT preselected, INSERT ONLY, and FULL REPLACEMENT shown only to dept_admin, which opens a typed-confirmation dialog;","newText":"   - the mode is chosen **before** Upload, as a radio group next to the file picker. UPSERT is preselected, INSERT ONLY is also offered, and FULL REPLACEMENT is shown to dept_admin only. Changing the mode re-runs the preview, and the preview header names the mode (\"Preview — UPSERT\"); see F.7;"},{"oldText":"3. **External Sources** (master_admin):","newText":"3. **External Sources** (shown to `perf.import` holders as a read-and-refresh list; Register, Edit and Delete only with `sources.manage`):"},{"oldText":"### G. Testing strategy","newText":"**F.7 Design specification (Design review).** Where F.1-F.6 and this section differ, this section wins. The screens are admin utility screens (OPERATE): calm, dense and readable, using the existing CSS variables in `index.html` (`--surface`, `--text`, `--muted`, `--red`, `--amber`, `--green`, `--radius`). No new styling system.\n\n1. **Flow.** Every import follows one linear flow inside its sub-tab: choose dataset or master type → choose mode → choose file → **Preview** (inline panel, not a modal) → resolve blockers and decisions → **Confirm** → result panel.\n2. **Preview layout, top to bottom:**\n   1. a red **Blocks commit** banner listing every reason (structure changed or standard columns missing, duplicate keys, missing decisions), each with a jump link;\n   2. **Needs your decision**: every tick box and reason field, grouped by type (sensitive changes, reactivations, reviewed-month changes, conflicts);\n   3. **Effect on results**, for example \"Derived results: 42 employee-months change; 3 move C → NC; 2 held (reviewed months)\", linking to an old → new table per employee / CP / month;\n   4. record-count chips with display labels (item 13);\n   5. the row table:\n      - paginated on the server at 100 rows per page;\n      - filtered by outcome and searchable by key;\n      - updated rows show the old → new value of each changed field.\n\n   Two existing helpers change:\n   - `showImportResults` (index.html:6771) stays only for the five legacy routes, and its \"Download rejected rows\" CSV becomes formula-safe.\n   - `confirmDestructive` (index.html:3318) gains `reasonRequired` and a custom `backupText`, because FULL REPLACEMENT deactivates rather than deletes. The typed confirmation string is `<DATASET_CODE> <from>..<to>`, written in AD, the calendar the window is shown in.\n3. **Hand-off when the uploader cannot finish.** A `perf.import` holder (dept_head) cannot tick reviewed months or reactivations, or resolve conflicts. When the preview needs any of these, it shows **Needs admin** with a **Send for review** button.\n   - The batch stays previewed with the status `awaiting_review`, a new value of `import_batches.status`.\n   - Its 24 h expiry is paused, for at most 7 days.\n   - A count badge appears on the Data Manager tab and on the sub-tab for `datasets.manage` holders.\n   - The admin opens the batch from Import History and resumes it in the same preview.\n4. **Needs attention strip** at the top of Performance Datasets, filterable by dataset. It has one card per queue, each with a count:\n   - **Missing from source**;\n   - **Rejected rows to fix in the report**, grouped by reason (unknown employee, not an owner of the CP on that date, unknown branch or sector, invalid status), downloadable for the Power Query owner;\n   - **Conflicts** (manual-row);\n   - **Held months**: reviewed months whose new values were not ticked, with **Re-derive now**;\n   - **Batches awaiting review**.\n\n   Each card opens its list, and each list states the fix. For example, a \"not an owner of the CP on that date\" group links to that CP's owners.\n5. **Long operations.**\n   - Confirm is disabled on the first click.\n   - Progress text sits in an `aria-live=\"polite\"` region: \"Importing 200,000 rows… do not close this tab\".\n   - If the client times out, the page polls `GET /api/imports/<batch>` and shows the final status instead of an error.\n   - While a commit runs, the department shows a banner: \"Import running (started by X at 14:02)\".\n   - Other write requests to that department get `import_running` (409) at once, with that message. They do not wait for the 5 s SQLite busy timeout (`MPCP_BUSY_TIMEOUT_MS`, `database/core.py`) and then fail as Busy. Quick Entry shows the same banner.\n6. **Decisions survive re-preview.**\n   - Ticks, reasons and classifications are stored per (batch, record key, decision type). They are re-applied after a stale re-preview.\n   - A decision whose underlying values changed is marked **re-check needed** and is not silently dropped.\n   - `preview_stale` says what changed: \"3 rows changed since your preview because of edits by X at 14:02\".\n7. **Dataset Setup**: a separate admin-only sub-tab (`datasets.manage`). Every report uses the C.0 layout, so setup is one short form:\n   - code and name, allowed companies, `source_system`;\n   - the CPs the dataset may feed;\n   - document key (`Doc_No` or `Doc_No + Doc_Line`);\n   - window source;\n   - extra columns to keep.\n\n   Uploading a sample checks the standard header and shows the first 20 rows with their validation results. The key choice is read-only after v1.\n8. **Messages and empty states.**\n   - **Data Model-only workbook:** if `xl/model/` exists and no matching table exists in `xl/tables/*`, show: \"This workbook keeps its data in the Excel Data Model, which MPCP cannot read. Load the query `Report_STPL_GDR` into a worksheet table, or export it as CSV.\" The message links the DM-0 steps.\n   - **No dataset defined:** \"No datasets yet. A dept admin creates one in Dataset Setup.\"\n   - **Dataset with no CP links:** \"This dataset feeds no CP yet; records are stored but no results change.\"\n   - **No sources:** \"No external sources registered.\"\n   - **No history:** \"No imports yet.\"\n   - **Zero rows after filters:** \"No rows match this filter.\"\n9. **Result panel.**\n   - Green \"Committed: 1,204 new, 88 updated\". When rows were rejected it is amber instead: \"Committed with exceptions: 14 rejected\", with the formula-safe rejected-rows CSV.\n   - It shows the score impact (\"42 employee-months updated, 3 now NC\"), each linked to \"View records\".\n   - It has **Undo this batch**, disabled with its reason when undo is blocked.\n10. **Undo.** A confirmation lists what will be reverted: counts per entity and the months re-derived. `batch_undo_blocked` and `undo_not_supported` name the blocking batch, entity or edit, with who and when, and link to it.\n11. **Two percentages (OD-DM5 option a).**\n    - The row badge reads \"NC (row rule ≥ 95 %)\".\n    - The secondary text reads \"Records: 470 / 500 compliant (94.0 %)\".\n    - A tooltip explains both.\n    - The same labels appear on dashboard cards, the MP/CP drill-down and View records.\n12. **Calendars.**\n    - Dates are shown as AD with BS in brackets: \"2026-04-15 (2083-01-02)\".\n    - Date pickers and the typed confirmation string use AD.\n    - FY and month labels use BS, as today.\n13. **Outcome display labels.** One table maps internal codes to labels and one-line tooltips. It is used in previews, result panels and Import History.\n\n    | Internal code | Label | Tooltip |\n    |---|---|---|\n    | `new` | New | \"Not in MPCP before; will be added\" |\n    | `updated` | Updated | \"Values changed since the last import\" |\n    | `unchanged` | Unchanged | \"Same as stored; nothing written\" |\n    | `reactivated` | Reactivate | \"Was deactivated; returns only if ticked\" |\n    | `skipped` | Skipped | \"Reactivation not ticked\" |\n    | `duplicate` | Duplicate key | \"Key appears more than once in this file\" |\n    | `rejected` | Rejected | \"See reason\" |\n    | `missing` | Missing from source | \"In MPCP, inside the window, not in this file\" |\n    | `deactivated` | Deactivated | \"Taken out of counts, not deleted\" |\n    | `removed` | Removed | \"Derived result removed, restorable by Undo\" |\n\n    The legacy routes keep their API names (added / replaced / skipped), and the UI shows them through the same table.\n14. **Templates.**\n    - Master templates have sheet `Data` (headers in row 1, data from row 2), sheet `Instructions` and sheet `Example`.\n    - The reader finds the header row by name and takes every row after it. Old templates whose example rows sit in the data area therefore show those rows as `new` in the preview, where the user can see and remove them, instead of losing or skipping a row silently.\n    - Datasets use the C.0 header. **Expected columns** downloads it as a CSV with the header and one example row, plus the M steps that add the columns.\n15. **Primary owner.** A \"Primary\" star toggle in the owners list of the CP edit modal calls `POST /api/cps/<id>/primary_owner`.\n16. **Drill-through.**\n    - Columns: Key, Event date, Branch, Sector, Raw status, Status, Counted, Employee.\n    - Pending and excluded rows are muted, with a reason tag.\n    - A footer reads \"Counted: 470 = result total 470\".\n    - The list is paginated at 100 rows.\n    - Staff who are refused see: \"You can only view records behind your own results.\"\n17. **Accessibility.**\n    - Each tick box and reason field has a label tied to its row key (`aria-label=\"Reason for <key>\"`).\n    - A blocked Confirm shows its reason as visible text beside it, not only reduced opacity.\n    - Progress and stale states use `aria-live`.\n    - Filter chips are buttons with `aria-pressed`.\n    - Focus returns to the triggering control after every dialog.\n    - Text contrast stays ≥ 4.5:1 using the existing `--text` / `--muted` on `--surface`.\n18. **Who sees which sub-tab.**\n\n    | Sub-tab | Visible with |\n    |---|---|\n    | Master Upload | `masters.import` or `masters.manage` |\n    | Performance Datasets | `perf.import` |\n    | Dataset Setup | `datasets.manage` |\n    | External Sources | `perf.import` |\n    | Import History | any import capability |\n\n    Staff and management_viewer see none of the new sub-tabs.\n19. **Responsive.**\n    - These are desktop-first admin screens (≥ 1024 px).\n    - Below 768 px, preview and drill-through tables scroll horizontally inside their panel, with a sticky key column.\n    - Confirm and Cancel become full-width buttons at the bottom.\n    - Touch targets are at least 44 px.\n\n### G. Testing strategy"},{"oldText":"Browser checks (gstack `/browse`, demo data, local port) cover each new sub-tab's happy path, preview filtering, the sensitive-change ticks, the FULL REPLACEMENT typed confirmation and the source-unavailable state.","newText":"Browser checks (gstack `/browse`, demo data, local port) cover:\n- each new sub-tab's happy path, preview filtering, the sensitive-change ticks, the FULL REPLACEMENT typed confirmation and the source-unavailable state;\n- design-review additions:\n  - changing the mode re-runs the preview;\n  - Send for review, then resume from Import History as admin;\n  - preview pagination with a 200,000-row file;\n  - decisions persist across a re-preview;\n  - the Data Model-only workbook message;\n  - Confirm is disabled after the first click, and the `import_running` banner shows on Quick Entry during a commit;\n  - the Needs attention cards' counts match their lists;\n  - keyboard-only completion of a preview with decisions."},{"oldText":"| T18 | Formula injection: uploaded `=HYPERLINK(...)`; export of a rejected row starting with `=` | Stored as text. Exported cell prefixed with `'`. |","newText":"| T18 | Formula injection: uploaded `=HYPERLINK(...)`; export of a rejected row starting with `=` | Stored as text. Exported cell prefixed with `'`, in every export: the new rejected-rows CSV, the drill-through CSV, `/api/perf/export` and the legacy `showImportResults` CSV. |"},{"oldText":"| T36 | Import performance | A synthetic 200,000-row file previews and commits in ≤ 60 s on the development machine; `import_batch_rows` holds entries only for non-unchanged outcomes. |","newText":"| T36 | Import performance | A synthetic 200,000-row file previews and commits in ≤ 60 s on the development machine; `import_batch_rows` holds entries only for non-unchanged outcomes. |\n| T37 | Mode before preview | A preview made in INSERT ONLY shows `rejected: exists` for existing keys, and the commit matches it; switching the mode re-runs the preview, not `preview_stale`. |\n| T38 | Hand-off | A dept_head preview with a reviewed-month change can be sent for review: status `awaiting_review`, expiry paused, admin badge count 1; the admin ticks it and commits the same batch. |\n| T39 | Import running | During a commit, `POST /api/perf/quick` returns `import_running` (409) at once, with the starter and start time, and no `Busy` error appears. |\n| T41 | Reference columns | An unknown `Emp_Code`, an employee who does not own `CP_Ref` on `Event_Date`, an unknown `Branch_Code` or `Sector_Code`, or a Status outside the four values each rejects its row with the reason. `Event_Date` on 1 Shrawan lands in month 1 of the new FY. A mismatching `FY` column warns. An employee not linked to the branch warns but still counts. |\n| T40 | Decisions persist | A sensitive-change tick and reason survive a re-preview; a decision whose row values changed is marked `re-check needed`. |"},{"oldText":"| T34 | Dashboard rendering of derived months | With OD-DM5 option (a), a 94 % derived month shows as NC in the row view and as 94 % in the record-weighted view; the existing dashboard numbers for manual rows are unchanged. |","newText":"| T34 | Dashboard rendering of derived months | With OD-DM5 option (a), a 94 % derived month shows the badge \"NC (row rule ≥ 95 %)\" and \"Records: 470 / 500 compliant (94.0 %)\" (labels checked, F.7 item 11); the existing dashboard numbers for manual rows are unchanged. |"},{"oldText":"### D. External file source design","newText":"**C.8 Reference mapping: employee, branch, sector and fiscal year.** Owner decision (14 Nov 2026): the report supplies these columns (C.0). MPCP validates them; it does not derive them.\n\n| MPCP field | Column | MPCP check | On failure |\n|---|---|---|---|\n| Employee | `Emp_Code` | an active employee of the department, and an owner of `CP_Ref` on `Event_Date` | row rejected with the reason (OD-DM18) |\n| Checking Point | `CP_Ref` | an active CP linked to this dataset | row rejected |\n| Branch | `Branch_Code` | exists in Locations | row rejected; the probe lists unknown codes |\n| Sector (segment) | `Sector_Code` | exists in Sectors | row rejected |\n| Fiscal year, month, quarter | `Event_Date` (`FY` optional) | `calendar_service`: AD → BS, FY from 1 Shrawan, `period_key`; an `FY` column is only cross-checked | a blank or out-of-range date, or a locked FY, rejects the row; an FY mismatch is a warning |\n| (warning only) | `Emp_Code` + `Branch_Code`/`Sector_Code` | the employee is linked to that branch and sector in MPCP | preview warning; the row still counts |\n\n- Each record stores `emp_id`, `cp_id`, `location_code`, `sector_code`, `fy` and `period_key`.\n- Monthly results stay per (employee, CP, month), as today.\n- For dataset-fed CPs, a record-weighted **by-branch / by-sector view** reads `ds_records`.\n- The probe (T27) reports every value MPCP would reject, so the report can be fixed before the first import.\n- **Existing dashboard defects found while checking this.** They are outside this plan's scope, and fixing them changes existing calculations, so they need the owner's approval (OD-DM16):\n  1. `/api/analytics/by_location` selects `p.loc`, a column `perf` does not have. The SQL error is swallowed, so **By Location always returns empty** (`app.py:3241-3262`; verified read-only: \"no such column: p.loc\").\n  2. `/api/analytics/by_sector` groups by the free-text `employees.dept` (values today: Logistics, Customs, VDoTM, Ops), not by the Sectors master (`app.py:3278-3290`).\n\n### D. External file source design"},{"oldText":"  period_key TEXT, location_code TEXT,\n","newText":"  period_key TEXT, location_code TEXT, sector_code TEXT,\n  cp_id TEXT NOT NULL, emp_id TEXT NOT NULL, status TEXT NOT NULL, raw_status TEXT,\n"},{"oldText":"| OD-DM15 | Is an ERP migration (NAV 2013 R2 → Business Central or other) planned within 12 months? | Information needed: it decides how much to invest in per-query definitions vs. waiting |","newText":"| OD-DM15 | Is an ERP migration (NAV 2013 R2 → Business Central or other) planned within 12 months? | Information needed: it decides how much to invest in per-query definitions vs. waiting |\n| OD-DM16 | Fix the two existing branch/sector dashboard defects (C.8): By Location always empty; By Sector grouped by `employees.dept` instead of the Sectors master | Yes, as a separate small patch with its own tests before DM-4, because the dataset branch and sector views depend on them. Existing branch and sector numbers will change (from empty or department-based to master-based) |\n| OD-DM17 | Branch and segment | **Decided by owner:** supplied as `Branch_Code` and `Sector_Code` columns; MPCP validates them against Locations and Sectors |\n| OD-DM18 | A row whose `Emp_Code` is not an owner of `CP_Ref` on `Event_Date` in MPCP | Reject the row with the reason, so MPCP's MP/CP assignments stay the authority. Alternative: accept with a warning |"},{"oldText":"**C.2 Dataset definitions.** A dataset definition is a row in `perf_datasets`. It is versioned: an edit creates a new version, and old batches keep the version they used. It holds:\n- `code`, `name` and `company` (STPL/SAP or a fixed value). Every dataset in this plan is an `event` dataset (dated records). Snapshot-type data (Vehicle Stock) has no compliance column and feeds no CP, so it is deferred to TODOS.md.\n- The column map: source header → field. The field types are `key`, `event_date`, `location_code`, `emp_code`, `compliance:<name>` and `attribute`. Unmapped columns are dropped. A mapped `emp_code` takes precedence in attribution when it names an active employee who owns the CP on the event date. Otherwise the normal rule applies, and the preview reports the mismatch.\n- `source_system`: the ERP and query the definition depends on (for example \"NAV 2013 R2 / Power Query Report_STPL_GDR, 2026-11\"). An ERP migration (for example to Business Central) means new definitions, checked again through the probe (OD-DM15).\n- The **record key**: an ordered list of mapped key fields, always including company.\n  - A new definition version may not change the key fields; changing the key means creating a new dataset code. Old records stay under the old dataset until an explicit, audited deactivation.\n  - Changing non-key mapped fields is allowed. Because `row_hash` covers the mapped non-key fields, the next upload shows those records as `updated` once, and the preview says why (\"definition v2 adds field X\").\n- **CP links**: for each compliance column, the CP `ref` it feeds and the **classification map**, which assigns each distinct value to C, NC, `pending` or `excluded`.\n  - A CP can be linked to at most one active dataset. Saving a definition that links an already-linked CP is refused, naming the other dataset (`cp_already_linked`). A dataset must be deactivated, which releases its CPs, before a replacement links them.\n  - Classifying an unknown value inline saves a new definition version. The pending preview is re-run against that version before commit, and the batch records it.\n- The **attribution rule**: how each (record, CP) pair becomes an employee (decision OD-DM3).\n  - The rule is chosen **per dataset** (OD-DM3), because accountability differs by process:\n    - `location`: the employee linked as primary to the record's location in `emp_locations`;\n    - `emp_code`: a mapped column;\n    - `cp_owner`: the rule below.\n  - It is evaluated at the record's `event_date`, against the effective-dated `cp_assignments`.\n  - Default: the CP's only open owner on that date. If the CP has several open owners, the one with `is_primary=1`.\n  - If the record has a mapped location, and exactly one owner of the CP on that date is linked to that location in `emp_locations`, that owner is used instead.\n  - No owner, several owners with no single primary, or several primaries: the pair is stored as **unattributed** (`emp_id` NULL). It is not counted, it is listed in the preview and on an \"Unattributed\" screen, and it does not block the commit.\n  - Live data today has 19 open CP assignments, all with `is_primary=0` (m0004 left primaries for the owner to name). DM-2 therefore adds the set-primary-owner action, and the owner names a primary for every CP with more than one owner before DM-4 derivation runs on real data (Phase 1 OD8). Owners added after m0004 start today, so a first back-filled file needs `Valid_From` on the ownership import (B.2 rule 6). The probe and every preview show the unattributed count.\n  - A later ownership change does not rewrite past months. A dept_admin can run an audited \"Recompute period\", which re-attributes and re-derives the chosen period.\n\n**C.3 Recommended unique keys (from the NAV query structure; each is verified on the first real file by the duplicate-key check, and a different key is configurable per dataset).** No key ever uses a row number, sheet position or upload time.\n\n| Dataset | Recommended record key | Why / caveat |\n|---|---|---|\n| Custom Clearance | `company + VIN` | One vehicle per CC memo line. If the inner join yields two CC memo lines per VIN, the first file shows duplicate keys and the owner adds `CC Memo No_` to the query output. |\n| STPL GDR / SAP GDR | `company + GDR No_ (+ Line No_ when the register is line-level)` | Fallback `company + Posted Invoice_ Shipment No_ + Location Code`. Confirm which document number the export keeps. |\n| Sahamati / Namsari | `company + Document Type Detail + Document No_ + VIN` | The query removes `Line No`. VIN makes the line unique within a memo. |\n| Vehicle Dispatch | `company + No_ (dispatch header)` | Header-level table. |\n| Vehicle Stock | not in this plan | Snapshot data with no compliance column; feeds no CP. Deferred (TODOS.md). |\n\nHash identity, a SHA-256 over selected fields, is **not** used as the key, because a changed field would create a new identity. It **is** used as `row_hash` over the mapped non-key fields to detect \"unchanged\" in O(1).\n\n","newText":"**C.0 Standard performance upload format (owner decision, 14 Nov 2026).** Every performance report is changed in Power Query to deliver the same columns, one row per document (line) per CP. MPCP therefore does not map columns, classify labels or work out the employee, branch or sector. It **validates** what the report says. Where C.2, C.3, C.8 or any other section describes mapping, classification maps or attribution rules, this section replaces it.\n\n| Column | Required | Meaning | MPCP check (failure rejects that row, with the reason) |\n|---|---|---|---|\n| `Company` | yes | STPL or SAP | must be one of the dataset's allowed companies |\n| `Doc_No` | yes | source document number (GDR No_, VIN, Document No_, dispatch No_) | not blank |\n| `Doc_Line` | when the source is line-level | line number, or a second identifier such as VIN | not blank when the dataset's key includes it |\n| `CP_Ref` | yes | the Checking Point this row measures | an active CP linked to this dataset |\n| `Emp_Code` | yes | the employee accountable for this row | an active employee of this department, and an owner of `CP_Ref` on `Event_Date` according to `cp_assignments` (OD-DM18) |\n| `Event_Date` | yes | the date that sets the month: the date the query filters its window on | a valid date, inside BS 1975–2100; its FY is not locked |\n| `Branch_Code` | yes | branch | exists in Locations (`locations.code`) |\n| `Sector_Code` | yes | segment | exists in Sectors (`sectors.code`) |\n| `Status` | yes | `C`, `NC`, `PENDING` or `EXCLUDED` (case-insensitive) | any other value rejects the row with the value named; MPCP never guesses |\n| `Raw_Status` | optional | the report's own label, for example \"C In Transit\" | shown in drill-through only |\n| `FY` | optional | the report's fiscal year | cross-check only: a mismatch with MPCP's calendar is a warning |\n| `Window_From`, `Window_To` | optional | the report's StartDate / EndDate, the same on every row | used as the coverage window; otherwise the `ReportRange` table, otherwise entered at upload |\n| any other column | optional | kept for drill-through only if listed in the dataset's \"keep\" list | all others are dropped (for example drivers' mobile numbers) |\n\nRules that follow from this format:\n- **Record key** = `Company + Doc_No (+ Doc_Line) + CP_Ref`.\n  - A document line measured against two CPs is two rows: Power Query unpivots the compliance columns, and MPCP supplies that M step.\n  - Re-sorting or re-uploading the file never changes a row's identity.\n- **Results:**\n  - `perf` is derived per (`Emp_Code`, `CP_Ref`, month): `total` = rows with Status C or NC, `compliant` = rows with Status C.\n  - `PENDING` and `EXCLUDED` rows are stored and shown, but not counted.\n- **Warnings only** (the row still counts):\n  - the employee is not linked in MPCP to that `Branch_Code` or `Sector_Code`;\n  - the `FY` column disagrees with MPCP's calendar.\n- **Standard header check:**\n  - A file missing a required column fails as `structure_changed`, listing the missing columns.\n  - Extra columns are ignored unless kept.\n- Primary owners are no longer needed for attribution. The owner-on-date check still needs correct assignment dates, so the ownership import keeps `Valid_From` (B.2 rule 6).\n- What MPCP still does itself:\n  - fiscal year, month and quarter from `Event_Date` with its own calendar;\n  - duplicate, window, missing and reactivation handling;\n  - the FY lock, manual-row conflicts and the dataset-fed guard;\n  - history and undo.\n\n**C.2 Dataset definitions (simplified by C.0).** A dataset is one report. Its definition is versioned, and the key choice cannot change between versions; a new key means a new dataset code. It holds:\n- `code`, `name`, the allowed `Company` values and `source_system` (for example \"NAV 2013 R2 / Power Query Report_STPL_GDR, 2026-11\");\n- the CPs it may feed. A CP is linked to at most one active dataset (`cp_already_linked`); deactivating a dataset releases its CPs;\n- the document key: `Doc_No` or `Doc_No + Doc_Line`;\n- the window source: the `Window_From`/`Window_To` columns, the `ReportRange` table, or entered at upload;\n- the extra columns to keep for drill-through.\n\n**C.3 What each report puts in the standard columns** (from the current Power Query logic; confirmed by the probe on the first real file):\n\n| Report (query) | `Doc_No` | `Doc_Line` | `Event_Date` | Rows per document |\n|---|---|---|---|---|\n| STPL GDR / SAP GDR | GDR No_ | Line No_ | Posted Invoice_ Shipment Date | one per CP: dispatch and receipt |\n| Custom Clearance | VIN | — | PP Date | one per CP: CC, registration, BOE dispatch |\n| Sahamati / Namsari | Document No_ | VIN | Sahamati Requested Date / Sahamati Memo.Requested Date | one per CP |\n| Vehicle Dispatch | No_ (dispatch header) | — | Dispatch DateTime | one per CP |\n| Vehicle Stock | not in this plan (snapshot data, no CP) | | | |\n\nNo key ever uses a row number, a sheet position or the upload time. `row_hash` covers the non-key columns (Status, Emp_Code, Branch_Code, Sector_Code, Event_Date, Raw_Status and the kept columns), so a change to any of them counts as an update.\n\n"},{"oldText":"CREATE TABLE ds_record_compliance(                      -- one row per (record, CP)\n  record_id INTEGER NOT NULL, cp_id TEXT NOT NULL, raw_value TEXT, class TEXT NOT NULL,\n  emp_id TEXT,                                          -- attribution per (record, CP); NULL = unattributed\n  PRIMARY KEY(record_id, cp_id)\n);\n","newText":"CREATE INDEX ix_ds_records_cp ON ds_records(cp_id, period_key, emp_id);   -- one CP, employee and status per record (C.0)\n"},{"oldText":"It reads `ds_records`/`ds_record_compliance`, joined to the connection's `perf` view.","newText":"It reads `ds_records`, joined to the connection's `perf` view."},{"oldText":"- compliance values not present in the classification map. **An unknown value blocks the commit** until an admin classifies it, so a new status never becomes C or NC by default.","newText":"- `Status` must be C, NC, PENDING or EXCLUDED (C.0); any other value rejects that row with the value named, so MPCP never guesses a status. `Emp_Code`, `CP_Ref`, `Branch_Code` and `Sector_Code` are validated as in C.8."},{"oldText":"| OD-DM2 | Change each `Report_*` query to load to a worksheet table in a separate table-only workbook (or export one CSV per query) | Required before DM-3 can be tested on real data |","newText":"| OD-DM2 | Report changes | **Decided by owner (14 Nov 2026):** each `Report_*` query adds the C.0 columns (Company, Doc_No, Doc_Line, CP_Ref, Emp_Code, Event_Date, Branch_Code, Sector_Code, Status; optional Raw_Status, FY, Window_From/To), unpivots to one row per CP and loads to a table-only workbook or a CSV. MPCP supplies the M steps |"},{"oldText":"| OD-DM3 | Attribution per dataset: who is accountable for each record (CP owner, location head, or a mapped employee column) | Evaluated at event_date. The CP's only owner, or its primary owner when it has several, except when exactly one CP owner is linked to the record's location, in which case that owner. Otherwise the pair is unattributed (listed, not counted) |","newText":"| OD-DM3 | Who is accountable for each row | **Decided by owner:** the mandatory `Emp_Code` column, paired with `CP_Ref` in the same row |"},{"oldText":"| OD-DM4 | Classification of each compliance value (e.g. \"C Pending Dispatch\", \"C In Transit\", \"Pending Sahamati NC\") as C / NC / pending / excluded | Admin classifies per dataset; unknown values block; MPCP never guesses |","newText":"| OD-DM4 | Classification of raw labels (\"C In Transit\", \"C Pending Dispatch\", …) | **Decided by owner:** done in Power Query into `Status` = C / NC / PENDING / EXCLUDED; the original label goes in `Raw_Status`; MPCP rejects any other Status |"},{"oldText":"**Decisions that block the first dataset:** OD-DM2, OD-DM3, OD-DM4, OD-DM5 and OD-DM14. The rest can be decided when their phase starts.","newText":"**Decisions that block the first dataset:** OD-DM5, OD-DM14 and OD-DM18. OD-DM2, OD-DM3, OD-DM4 and OD-DM17 are decided. The rest can be decided when their phase starts."},{"oldText":"Decide OD-DM1–13. Change each `Report_*` query to load into a worksheet table in a separate table-only workbook (or export one CSV per query). Primary owners are named after DM-2 delivers the action. ","newText":"Decide the open decisions. Add the C.0 columns to each `Report_*` query (MPCP supplies the M steps, including the unpivot to one row per CP) and load it to a table-only workbook or a CSV. "},{"oldText":"the probe reports zero duplicate keys and lists every distinct compliance value for OD-DM4 |","newText":"the probe confirms the C.0 header, zero duplicate keys, and lists every `Emp_Code`, `CP_Ref`, `Branch_Code`, `Sector_Code` and `Status` value MPCP would reject |"},{"oldText":"| T11 | Unknown compliance value (\"C Partially\") | Commit blocked until classified. |","newText":"| T11 | Status outside the four allowed values (\"C Partially\") | That row is rejected with the value named; the rest commits. |"},{"oldText":"| T28 | Attribution without primaries | A CP with one open owner (`is_primary=0`) attributes to that owner; a CP with two non-primary owners and no location match leaves pairs unattributed, listed, not counted; naming a primary then **Recompute period** attributes them. |","newText":"| T28 | Ownership on date | An `Emp_Code` that became owner of `CP_Ref` only after `Event_Date` is rejected with the reason; after a `Valid_From` back-date on the ownership import, the same file commits. |"},{"oldText":"| T27 | Probe tool | `python -m tools.probe_dataset FILE (--sheet S \\| --table T) --key COL[,COL...] --compliance COL[,COL...] --date COL` reports row count, duplicate keys (with row numbers), distinct compliance values per column, and the min/max date. It opens the file read-only, applies the same file limits, and writes nothing (DB hashes unchanged). |","newText":"| T27 | Probe tool | `python -m tools.probe_dataset FILE (--sheet S \\| --table T) --dataset CODE` checks the C.0 header, reports row count, duplicate keys (with row numbers), the min/max `Event_Date`, and every `Emp_Code`, `CP_Ref`, `Branch_Code`, `Sector_Code` and `Status` value MPCP would reject, with counts. It opens the file read-only, applies the same file limits, and writes nothing (DB hashes unchanged). |"},{"oldText":"runs the key-uniqueness check and lists unknown compliance values.","newText":"runs the key-uniqueness check and lists every value MPCP would reject (C.8)."},{"oldText":"zero rejected rows, zero unknown compliance values, no structure change","newText":"zero rejected rows, no structure change"},{"oldText":"`perf_datasets`, `ds_records`, `ds_record_compliance`, `ds_record_history`.","newText":"`perf_datasets`, `ds_records`, `ds_record_history`."},{"oldText":"\"Missing from source: N\" and unknown compliance values, with an inline classify control for admins;","newText":"\"Missing from source: N\" and the rejected rows grouped by reason (C.8);"},{"oldText":"   - A \"Dataset definitions\" area (dept_admin+) edits the column map, key, CP links, classification and attribution, and saves a new version.","newText":"   - Dataset definitions are edited in Dataset Setup (F.7 item 7)."},{"oldText":"   - **Unattributed**: (record, CP) pairs with no employee, with **Recompute period** to run after owners are fixed.","newText":"   - **Rejected rows**: rows rejected for an unknown employee, an employee who is not an owner of the CP on that date, an unknown branch or sector, or an invalid status. Grouped by reason and downloadable for the Power Query owner. **Recompute period** re-runs a period after ownership dates are corrected."},{"oldText":"| `/api/datasets/<id>/missing`, `/api/datasets/<id>/unattributed` |","newText":"| `/api/datasets/<id>/missing`, `/api/datasets/<id>/rejected` |"},{"oldText":"CP links, classification, attribution, `_upsert_perf` extraction + derivation","newText":"CP links, C.0 validation, `_upsert_perf` extraction + derivation"},{"oldText":"Because derivation needs primaries, the set-primary-owner action and `Valid_From` ship with DM-4.","newText":"`Valid_From` back-dating of ownership ships with DM-4, because the owner-on-date check (C.0) needs it."},{"oldText":"6. **Missing from source** and **Unattributed** lists","newText":"6. **Missing from source** and **Rejected rows** lists"}]} -->

<!-- autoplan-baseline-edits:ceo {"sourceSha256":"e343259df9a80b8fc03fccece3c4f25826f6bf6daef0e5eba8347b104c042eca","replacements":[{"oldText":"Supply one real file per dataset. | — | new `tools/probe_dataset.py` (read-only; reuses `tools/_cli.py`) | — |","newText":"Supply one real file per dataset. | new `tools/probe_dataset.py` (standalone, read-only, own read limits; its reader becomes the first part of `services/import_readers.py`; reuses `tools/_cli.py`) | — | — |"},{"oldText":"Any new data must therefore land in `perf` with exactly today's shape and through `write_result`, so that dashboards and calculations stay unchanged.","newText":"Any new data must therefore land in `perf` with exactly today's shape and through the same upsert code `write_result` uses, so that dashboards and calculations stay unchanged."},{"oldText":"It writes them **through `write_result()`** with a new internal mode `derive`, which recomputes and sets the row and is never additive. Dashboards keep reading `perf` unchanged.","newText":"It writes them through `_upsert_perf(conn, ...)`, a transaction-free helper extracted from the body of `write_result()`. `write_result()` keeps calling the same helper inside its own `BEGIN IMMEDIATE`, so its behaviour does not change. Derivation calls the helper inside the batch transaction. Calling `write_result()` per row would not work: `core.immediate` commits any pending transaction first (`database/core.py:43`), which would break batch atomicity.\n- Derivation recomputes and sets the row; it is never additive. It runs as a system actor recorded with the batch id and the committing user. It skips per-user ownership checks, but enforces the CP-active and FY-lock checks. It sets status by the OD-DM5 rule, not `calc_status`. Dashboards keep reading `perf` unchanged."},{"oldText":"- `perf` and `write_result` (plus the new `derive` mode);","newText":"- `perf` and `write_result` (its upsert body is extracted into `_upsert_perf`, which derivation reuses);"},{"oldText":"CP links, classification, attribution, `write_result(mode='derive')`, `perf.source`","newText":"CP links, classification, attribution, `_upsert_perf` extraction + derivation, `perf.source`"},{"oldText":"Existing rows get NULL, meaning legacy. No existing value is rewritten.","newText":"Existing rows get NULL, meaning legacy. No existing value is rewritten.\n- **Counting rules:**\n  - `total` = records classified C + NC, and `compliant` = C.\n  - `pending` and `excluded` records are not counted, but they are shown in drill-through.\n  - No derived row is created for a key with no counted records.\n  - When an existing derived row drops to zero counted records, it is removed (OD-DM13). It is derived data: the removal is audited, and its before-image is kept in `import_batch_rows`, so Undo restores it.\n  - A zero row cannot be kept: several dashboard queries count rows (`COUNT(*)`, `app.py:3462`, `:4205`), so a kept zero row would lower their percentages.\n  - A manual row is never touched."},{"oldText":"- The **record key**: an ordered list of mapped key fields, always including company.","newText":"- `source_system`: the ERP and query the definition depends on (for example \"NAV 2013 R2 / Power Query Report_STPL_GDR, 2026-11\"). An ERP migration (for example to Business Central) means new definitions, checked again through the probe (OD-DM15).\n- The **record key**: an ordered list of mapped key fields, always including company.\n  - A new definition version may not change the key fields; changing the key means creating a new dataset code. Old records stay under the old dataset until an explicit, audited deactivation.\n  - Changing non-key mapped fields is allowed. Because `row_hash` covers the mapped non-key fields, the next upload shows those records as `updated` once, and the preview says why (\"definition v2 adds field X\")."},{"oldText":"   - **Undo batch** (dept_admin): restores before-images if no later batch touched the same records. Otherwise it is refused, naming the later batch.","newText":"   - **Undo batch** (dept_admin, with a reason). It is refused (`batch_undo_blocked`) if any later batch touched the same keys, or if any entity's current values differ from the batch's `after_json` (a later UI edit, deactivation, recompute or lock). Undo never overwrites a later change. Everything runs in one transaction:\n     - **Dataset batch:**\n       - records the batch created are **deactivated** (reason `undo <batch>`), never deleted;\n       - updated records get their before-image back from `ds_record_history`;\n       - `missing_since` flags set by the batch are cleared, and flags the batch cleared are set again;\n       - records the batch reactivated are deactivated again with their original reason;\n       - FULL REPLACEMENT deactivations are reversed;\n       - the affected derived `perf` rows are recomputed.\n     - **Master batch:**\n       - rows the batch inserted are deactivated by each table's own flag: employees, MPs and CPs `deleted_at`; locations, lookup masters and departments `active=0`; role templates `status='inactive'`;\n       - a batch that inserted sectors (the one table with no flag column) cannot be undone, and the Undo button says why (`undo_not_supported`);\n       - link rows the batch inserted (`emp_locations`, `emp_sectors`, `emp_roles`) are removed. They are the batch's own rows, and their after-image stays in `import_batch_rows`;\n       - updated fields get their `before_json` values back, with a new version snapshot (reason `undo <batch>`);\n       - owner rows the batch added to the legacy owner tables are removed, and rows it removed are added back. `reconcile` then closes or opens assignments as new rows; effective-dated history is never rewritten."},{"oldText":"| T16 | Rollback / Undo batch | Before-images restored. A later batch blocks the undo. FULL REPLACEMENT undo re-activates deactivated rows. |","newText":"| T16 | Rollback / Undo batch | Dataset undo: created records deactivated (not deleted), updated ones restored, missing flags cleared, derived perf recomputed. Master undo: inserts deactivated by the table's flag, sector inserts refused (`undo_not_supported`), link rows the batch added removed, fields restored with a version snapshot, assignments reverted. FULL REPLACEMENT undo re-activates deactivated rows. Reactivations and cleared missing flags reversed. A later batch on the same keys, or any later UI edit to an entity the batch wrote, blocks the undo (`batch_undo_blocked`). |"},{"oldText":"  base_version INTEGER                                  -- dataset/master change counter seen at preview","newText":"  expires_at TEXT                                       -- previewed batches expire 24 h after preview"},{"oldText":"compliance values not present in the classification map. **An unknown value blocks the commit** until an admin classifies it, so a new status never becomes C or NC by default.","newText":"compliance values not present in the classification map. **An unknown value blocks the commit** until an admin classifies it, so a new status never becomes C or NC by default.\n\n**Commit rules.**\n- **Changes to reviewed months** (OD-DM14). Compliance values depend on refresh time (A.4.3), so a refresh can move an old month. The preview lists every derived (emp, CP, month) whose values would change in a month older than the previous month (\"this batch changes N already-reviewed months\"). Committing those changes needs an explicit tick by a `datasets.manage` holder; otherwise those months keep their current values and the records stay pending re-derivation.\n- Rows rejected in the preview are skipped, and the commit proceeds for the rest.\n- Duplicate keys within the file block the commit.\n- **Stale-preview re-check:**\n  - Inside the commit transaction every row is classified again against the current DB.\n  - If any row's outcome differs from the stored preview, the commit aborts with `preview_stale`, writes nothing, and the user re-previews.\n  - This covers masters and datasets alike, including edits made through other screens since the preview.\n- **Lifecycle:**\n  - Every upload (manual or source) is parsed on arrival. MPCP keeps `data/imports/<batch>/source.mapped.csv` (mapped columns only) and the original file's SHA-256, then deletes the original.\n  - A previewed batch that is not committed within 24 h becomes `expired`, and its CSV is deleted (its row outcomes stay).\n  - The mapped CSVs of the last 5 committed batches per dataset, master type or source are kept (OD-DM12). They can be re-imported with the same definition.\n\n**Legacy routes after wrapping** (single request: preview and commit happen in one call and one transaction, as today's routes behave). The write checks of `write_result` (capability, link, CP, ownership, FY lock) are extracted into `check_write(db, user, ...)`, which both `write_result` and the batch path call.\n\n| Route | Duplicate keys in file | Semantics kept from today | Outcome names (`_import_summary`) |\n|---|---|---|---|\n| `employees/import`, `mps/import_excel`, `cps/import_excel` | both rows rejected; the rest commits | upsert on the key; R5 fixes apply (blank keeps the value, unknown MP_Ref rejected, unknown owner codes rejected) | new→added, updated→replaced, unchanged→skipped (`unchanged`), rejected/duplicate→rejected |\n| `perf/import` | today's per-row rule | mode `skip`: an existing (emp, CP, month) is skipped | added, skipped (`exists`), rejected |\n| `perf/import_simple` | today's per-row rule: for `perf.edit` holders the last row of a month wins (`replaced`, audited as `PERF_REPLACE` in the same transaction); for others the second row is rejected | modes `replace`/`skip` as today | added, replaced, rejected |\n\nIn DM-1 only atomicity and batch history are new for these routes. DM-4 adds the dataset-fed guard and stamps `source='import'` on the rows they write, once `m0006`/`m0007` exist."},{"oldText":"Row counts and hashes of every existing table unchanged. |\n\n| T25 | Reconciliation after commit | `file rows = new + updated + unchanged + duplicate + rejected`. For each touched period: active counted records per (emp, CP) equal the derived `perf.total`. A mismatch marks the batch `failed` and rolls back. |","newText":"Row counts and hashes of every existing table unchanged. |\n| T25 | Reconciliation after commit | From `counts_json` (unchanged rows are counted, not stored row by row): `file rows = new + updated + unchanged + reactivated + skipped + rejected` (duplicates block the commit; `skipped` = a `reactivated` candidate left unticked). For every (emp, CP, period) key that this batch derived, the counted records equal the derived `perf.total`. Keys reported as manual-row conflicts or locked-FY rows are excluded from the check and listed. A mismatch marks the batch `failed` and rolls back. A batch with a manual-row conflict still commits. |\n| T28 | Attribution without primaries | A CP with one open owner (`is_primary=0`) attributes to that owner; a CP with two non-primary owners and no location match leaves pairs unattributed, listed, not counted; naming a primary then **Recompute period** attributes them. |\n| T29 | Reactivation | A key deactivated by undo appears as `reactivated` in the next preview; without the tick it is skipped; with it the record is active again and counted. |\n| T30 | Dataset-fed guard | Quick Entry, `POST /api/perf`, both legacy perf imports, `PUT`/`DELETE /api/perf/<pid>` and bulk delete on a dataset-fed CP or derived row return `dataset_fed_cp`; derivation still writes. |\n| T31 | Zero-count derived row | Deactivating the last counted records of a derived key removes its row (audited, before-image kept); Undo restores it; dashboard percentages equal those of a dataset without that key. |\n| T32 | Legacy routes | Each wrapped route returns today's outcome names; `perf/import_simple` with two rows for one month keeps today's last-wins / second-rejected behaviour; an injected fault leaves the DB unchanged. |\n| T33 | One dataset per CP; separate migrations | Linking a CP already linked to another active dataset returns `cp_already_linked`. m0005..m0008 each apply once on copies, in phase order, without changing existing rows. |"},{"oldText":"It reads `ds_records`/`ds_record_compliance` only, within the viewer's existing read scope (staff see only their own rows, through the same `perf` scope rule).","newText":"The list holds every record behind the row, including pending, excluded and unattributed ones. Each has a `counted` flag, and the counted subset equals `perf.total`. It reads `ds_records`/`ds_record_compliance`, joined to the connection's `perf` view.\n   - Staff connections already see only their own `perf` rows through the TEMP VIEW created in `get_db` (`app.py:154-180`). In addition, the route checks that the requested row's `emp_id` is the staff user's own employee, and returns 403 otherwise.\n   - The new route gets a `POLICY` entry `{GET: reports.view}`.\n   - The CSV export of the list is part of this accepted item."},{"oldText":"  period_key TEXT, location_code TEXT, emp_id TEXT,\n","newText":"  period_key TEXT, location_code TEXT,\n"},{"oldText":"  record_id INTEGER NOT NULL, cp_id TEXT NOT NULL, raw_value TEXT, class TEXT NOT NULL,\n  PRIMARY KEY(record_id, cp_id)","newText":"  record_id INTEGER NOT NULL, cp_id TEXT NOT NULL, raw_value TEXT, class TEXT NOT NULL,\n  emp_id TEXT,                                          -- attribution per (record, CP); NULL = unattributed\n  PRIMARY KEY(record_id, cp_id)"},{"oldText":"- The **attribution rule**: how a record becomes an employee (see decision OD-DM3).","newText":"- The **attribution rule**: how each (record, CP) pair becomes an employee (decision OD-DM3).\n  - The rule is chosen **per dataset** (OD-DM3), because accountability differs by process:\n    - `location`: the employee linked as primary to the record's location in `emp_locations`;\n    - `emp_code`: a mapped column;\n    - `cp_owner`: the rule below.\n  - It is evaluated at the record's `event_date`, against the effective-dated `cp_assignments`.\n  - Default: the CP's only open owner on that date. If the CP has several open owners, the one with `is_primary=1`.\n  - If the record has a mapped location, and exactly one owner of the CP on that date is linked to that location in `emp_locations`, that owner is used instead.\n  - No owner, several owners with no single primary, or several primaries: the pair is stored as **unattributed** (`emp_id` NULL). It is not counted, it is listed in the preview and on an \"Unattributed\" screen, and it does not block the commit.\n  - Live data today has 19 open CP assignments, all with `is_primary=0` (m0004 left primaries for the owner to name). DM-2 therefore adds the set-primary-owner action, and the owner names a primary for every CP with more than one owner before DM-4 derivation runs on real data (Phase 1 OD8). Owners added after m0004 start today, so a first back-filled file needs `Valid_From` on the ownership import (B.2 rule 6). The probe and every preview show the unattributed count.\n  - A later ownership change does not rewrite past months. A dept_admin can run an audited \"Recompute period\", which re-attributes and re-derives the chosen period."},{"oldText":"| OD-DM3 | Attribution: how a dataset record becomes an employee's result | Primary CP owner; when a location column is mapped and the location has an assigned owner (`emp_locations`), that employee |","newText":"| OD-DM3 | Attribution per dataset: who is accountable for each record (CP owner, location head, or a mapped employee column) | Evaluated at event_date. The CP's only owner, or its primary owner when it has several, except when exactly one CP owner is linked to the record's location, in which case that owner. Otherwise the pair is unattributed (listed, not counted) |"},{"oldText":"- dates parse (Excel serials, ISO, `dd/mm/yyyy`; the NAV `1753-01-01` sentinel counts as empty);","newText":"- **file limits** (configurable):\n  - the parts actually read (worksheets, sharedStrings, tables) ≤ 20 MB compressed in total (`MPCP_IMPORT_MAX_MB`); the whole upload ≤ the existing request cap (`MAX_CONTENT_LENGTH`, 55 MB). A 15 MB Data Model inside the workbook therefore does not cause a rejection. DM-0 still recommends a separate table-only workbook or CSV per query, and the probe reports the file and part sizes;\n  - ≤ 200,000 data rows;\n  - each worksheet or sharedStrings part ≤ 100 MB uncompressed, with a compression ratio ≤ 100;\n  - parts under `xl/model/` and `customXml/` (Data Model, Power Query) are never read and do not count toward the limits;\n  - tables are resolved by name by parsing `xl/tables/*.xml` (table name → sheet and cell range), because openpyxl's read-only worksheets expose no tables. The range is then streamed with `read_only=True, data_only=True`. `ReportRange` is read the same way;\n- for `event` datasets, `event_date` must map to the column that the source query filters its window on (A.4 table), otherwise window-scoped missing detection is wrong. The preview warns about records dated outside the window;\n- `ReportRange` cells are read as cached values (`data_only=True`). A cell with no cached value means the window must be entered by hand;\n- dates parse (Excel serials, ISO, `dd/mm/yyyy`; the NAV `1753-01-01` sentinel counts as empty);"},{"oldText":"Existing six import routes become thin wrappers over the engine, so old templates keep working.","newText":"The five import routes become thin wrappers over the engine, so old templates keep working: `employees/import`, `mps/import_excel`, `cps/import_excel`, `perf/import` and `perf/import_simple`. The Creator preview parser (`/api/mpcp/upload_excel`) only adopts the hardened reader."},{"oldText":"| T27 | Probe tool | `tools/probe_dataset.py <file> --key ...` reports duplicate keys and distinct compliance values. It opens the file read-only and writes nothing (DB hashes unchanged). |","newText":"| T34 | Dashboard rendering of derived months | With OD-DM5 option (a), a 94 % derived month shows as NC in the row view and as 94 % in the record-weighted view; the existing dashboard numbers for manual rows are unchanged. |\n| T35 | Reviewed-month changes | A refresh that changes a month older than the previous month lists it in the preview; without the tick that month keeps its values; with it the month is re-derived and audited. |\n| T36 | Import performance | A synthetic 200,000-row file previews and commits in ≤ 60 s on the development machine; `import_batch_rows` holds entries only for non-unchanged outcomes. |\n| T27 | Probe tool | `python -m tools.probe_dataset FILE (--sheet S \\| --table T) --key COL[,COL...] --compliance COL[,COL...] --date COL` reports row count, duplicate keys (with row numbers), distinct compliance values per column, and the min/max date. It opens the file read-only, applies the same file limits, and writes nothing (DB hashes unchanged). |"},{"oldText":"Decide OD-DM1–12. Change each `Report_*` query to also \"Load To → Table\" on its own sheet (or export CSV). ","newText":"Decide OD-DM1–13. Change each `Report_*` query to load into a worksheet table in a separate table-only workbook (or export one CSV per query). Primary owners are named after DM-2 delivers the action. "},{"oldText":"- conflicts with existing records: the same key previously deactivated is reported, not silently revived;","newText":"- keys that match a **deactivated** record (deactivated by undo, by missing-record deactivation or by FULL REPLACEMENT) get the preview outcome `reactivated`, with the original deactivation reason. They are reactivated only after an explicit tick by a `datasets.manage` holder; otherwise they are skipped;"},{"oldText":"-- new|updated|unchanged|duplicate|rejected|missing|deactivated","newText":"-- new|updated|unchanged|reactivated|skipped|duplicate|rejected|missing|deactivated|removed"},{"oldText":"- CPs linked to an active dataset reject Quick Entry with \"This CP is filled from dataset X\" (OD-DM7), so a later refresh cannot silently erase hand-entered values.","newText":"- **One guard for dataset-fed CPs** (OD-DM7): `assert_not_dataset_fed(db, cp_id, row=None)`.\n  - It runs in `_upsert_perf` (skipped only for derivation), in `PUT`/`DELETE /api/perf/<pid>` and in `/api/perf/bulk_delete`.\n  - It rejects any non-derivation write to a CP linked to an active dataset, and any edit or delete of a row whose `source` is `dataset:*`, with \"This CP is filled from dataset X\" (`dataset_fed_cp`).\n  - This covers Quick Entry, `POST /api/perf`, both legacy perf imports and hand edits, so a later refresh cannot silently erase hand-entered values.\n  - The guard applies only to CPs linked to an **active** dataset. Deactivating a dataset releases its CPs; its `dataset:*` rows stay as they are and become editable under the normal rules.\n- **Conflict resolution** (`datasets.manage`, audited, before-image kept in the batch). A manual-row conflict is listed until resolved with one of two actions:\n  - **Keep manual**: the manual row stays, and the derived values for that key are dropped from this and later batches until released.\n  - **Replace with derived**: the manual row is overwritten with the derived values and `source` becomes `dataset:<code>`.\n  - Only this action bypasses the guard.\n- **Hand-over between datasets**: derivation adopts any `dataset:*` row on a CP that its dataset now feeds, for example when a new dataset code replaces an old one."},{"oldText":"| OD-DM7 | Dataset-fed CPs reject manual Quick Entry | Yes |","newText":"| OD-DM7 | Dataset-fed CPs reject every manual write: Quick Entry, perf API, legacy perf imports, edit, delete | Yes |"},{"oldText":"| T26 | Drill-through | A derived row's records list equals the records counted. Staff cannot list another employee's records (403). |","newText":"| T26 | Drill-through | The list holds every record of the row with a `counted` flag; the counted subset equals `perf.total`. Staff asking for another employee's row get 403. |"},{"oldText":"### E. Database change proposal (one migration, `m0005_imports`, through the existing runner with its pre-migration backup)","newText":"### E. Database change proposal (one migration per phase, through the existing runner, each with its pre-migration backup)"},{"oldText":"**New tables (department DB; the `import_*` tables also in master.db for department and lookup master imports):**","newText":"**Migrations:**\n- `m0005_imports` (DM-1): `import_batches` and `import_batch_rows` in the department DBs, and through a master-target step in master.db; the sector/role unique indexes.\n- `m0006_datasets` (DM-3): `perf_datasets`, `ds_records`, `ds_record_compliance`, `ds_record_history`.\n- `m0007_perf_source` (DM-4): `perf.source`.\n- `m0008_sources` (DM-5): `ext_sources`.\n\nCombined DDL:"},{"oldText":"- The migration is additive only. No existing row is changed.","newText":"- Every migration is additive only. No existing row is changed. Each is applied once, as recorded in `schema_migrations`, so each phase ships its own migration."},{"oldText":"`m0005` part 1: `import_batches`, `import_batch_rows`, sector/role unique indexes","newText":"`m0005_imports`: `import_batches`, `import_batch_rows` (department DBs + master.db), sector/role unique indexes"},{"oldText":"`m0005` part 2: dataset tables","newText":"`m0006_datasets`: dataset tables"},{"oldText":"`GET /api/datasets/records` route | `perf.source` column |","newText":"`GET /api/datasets/records` route | `m0007_perf_source`: `perf.source` column |"},{"oldText":"| `ext_sources` |","newText":"| `m0008_sources`: `ext_sources` |"},{"oldText":"| Sectors | dept DB | `code` (new partial unique index) |","newText":"| Sectors | dept DB | `code` (new unique index) |"},{"oldText":"| Role templates | dept DB | `code` (new partial unique index) |","newText":"| Role templates | dept DB | `code` (new unique index) |"},{"oldText":"   - copy the file to `data/imports/<batch>/source.xlsx`, retrying 3× with back-off when it is locked;","newText":"   - copy the file to a temporary file under `data/imports/<batch>/`, retrying 3× with back-off when it is locked (the temporary copy is deleted after parsing, OD-DM12);"},{"oldText":"and the retained copy of the last successfully imported file (kept for the last 5 successes per source).","newText":"and the retained mapped-columns copy of each successful refresh (OD-DM12)."},{"oldText":"| OD-DM12 | Retain copies of imported source files (last 5 per source, inside `data/imports/`, backed up with data) and store only mapped columns | Yes |","newText":"| OD-DM12 | Retention: after parsing, the original upload is deleted. MPCP keeps a mapped-columns CSV (re-importable with the same definition) plus the original SHA-256, for the last 5 committed batches per dataset, master type or source. Unmapped columns (e.g. drivers' mobile numbers) are never stored. These copies are not part of the DB backups | Yes |\n| OD-DM13 | A derived perf row whose counted records drop to zero is removed (audited, before-image kept, restored by Undo); keeping it would lower row-counting dashboards | Yes |\n| OD-DM14 | Changes to already-reviewed months (older than the previous month) need an explicit tick before commit | Yes; MPCP does not freeze months automatically |\n| OD-DM15 | Is an ERP migration (NAV 2013 R2 → Business Central or other) planned within 12 months? | Information needed: it decides how much to invest in per-query definitions vs. waiting |\n\n**Decisions that block the first dataset:** OD-DM2, OD-DM3, OD-DM4, OD-DM5 and OD-DM14. The rest can be decided when their phase starts."},{"oldText":"- **CP links**: for each compliance column, the CP `ref` it feeds and the **classification map**, which assigns each distinct value to C, NC, `pending` or `excluded`.","newText":"- **CP links**: for each compliance column, the CP `ref` it feeds and the **classification map**, which assigns each distinct value to C, NC, `pending` or `excluded`.\n  - A CP can be linked to at most one active dataset. Saving a definition that links an already-linked CP is refused, naming the other dataset (`cp_already_linked`). A dataset must be deactivated, which releases its CPs, before a replacement links them.\n  - Classifying an unknown value inline saves a new definition version. The pending preview is re-run against that version before commit, and the batch records it."},{"oldText":"Errors use the existing problem+json codes and are shown next to the field or row.","newText":"6. **Missing from source** and **Unattributed** lists (sections of the Performance Datasets sub-tab):\n   - **Missing from source**: records flagged missing, with a bulk **Deactivate** that requires a reason.\n   - **Unattributed**: (record, CP) pairs with no employee, with **Recompute period** to run after owners are fixed.\n   - Both actions are audited and recompute the affected `perf` rows.\n\n**Capabilities and routes.** Three capabilities are new: `masters.import` (dept_admin, master_admin), `datasets.manage` (dept_admin, master_admin) and `sources.manage` (master_admin). They are added to `ROLE_CAPS`, `GRANTED_BY` and `docs/capabilities.md`. Every route below gets a `POLICY` entry, and T21 checks each one.\n\n| Route | Method | Capability | Phase |\n|---|---|---|---|\n| `/api/imports/<kind>/template` | GET | `data.read` | DM-1 |\n| `/api/imports/preview` | POST | by kind: `masters.manage` (departments, lookups), `masters.import` (department masters, links), `perf.import` (datasets) | DM-1 / DM-3 |\n| `/api/imports/<batch>/commit` | POST | same as its preview; FULL REPLACEMENT also needs `perf.delete` | DM-1 / DM-3 |\n| `/api/imports`, `/api/imports/<batch>` | GET | any of `masters.manage`, `masters.import`, `perf.import` (row outcomes carry before/after values, so staff and management_viewer are excluded) | DM-1 |\n| `/api/imports/<batch>/undo` | POST | `masters.import` (master batch), `datasets.manage` (dataset batch) | DM-1 / DM-3 |\n| `/api/datasets`, `/api/datasets/<id>` | GET, POST, PUT | GET `data.read`; writes `datasets.manage` | DM-3 |\n| `/api/datasets/<id>/missing`, `/api/datasets/<id>/unattributed` | GET | `perf.import` or `datasets.manage` | DM-3 / DM-4 |\n| `/api/datasets/conflicts`, `/api/datasets/conflicts/<id>/resolve` | GET, POST | `datasets.manage` | DM-4 |\n| `/api/cps/<id>/primary_owner` | POST | `assign.manage` | DM-2 |\n| `/api/datasets/<id>/deactivate` | POST | `datasets.manage` | DM-3 |\n| `/api/datasets/<id>/recompute` | POST | `datasets.manage` | DM-4 |\n| `/api/datasets/records` | GET | `reports.view` (staff: own rows only) | DM-4 |\n| `/api/sources`, `/api/sources/<id>` | GET, POST, PUT, DELETE (soft) | GET `data.read`; writes `sources.manage` | DM-5 |\n| `/api/sources/<id>/preview` | POST | `sources.manage` | DM-5 |\n| `/api/sources/<id>/refresh` | POST | `perf.import` | DM-5 |\n\nErrors use the existing problem+json codes and are shown next to the field or row."},{"oldText":"`source_unavailable`, `source_outside_roots`, `batch_undo_blocked`.","newText":"`source_unavailable`, `source_outside_roots`, `batch_undo_blocked`, `undo_not_supported`, `dataset_fed_cp`, `cp_already_linked`."},{"oldText":"| T1–T8, T10, T11, T16 |","newText":"| T1–T8, T10, T11, T16, T29, T33 |"},{"oldText":"| T1, T4, T22, T23, T25, T26 + existing perf tests |","newText":"| T1, T4, T22, T23, T25, T26, T28, T30, T31 + existing perf tests |"},{"oldText":"| T6, T7, T9, T12, T13, T17–T21, T24 + existing 87 |","newText":"| T6, T7, T9, T12, T13, T17–T21, T24, T32 + existing 87 |"},{"oldText":"| T23 | Manual row collision | A derived key equal to an existing manual `perf` row → conflict reported, manual row untouched. |","newText":"| T23 | Manual row collision | A derived key equal to an existing manual `perf` row → conflict reported, manual row untouched. **Keep manual** leaves it and stops re-reporting. **Replace with derived** overwrites it, audited, with the before-image restorable by Undo. A new dataset replacing an old one adopts the old `dataset:*` rows. |"},{"oldText":"  batch_id TEXT NOT NULL, row_no INTEGER NOT NULL, record_key TEXT,","newText":"  id INTEGER PRIMARY KEY AUTOINCREMENT, batch_id TEXT NOT NULL,\n  row_no INTEGER,                                       -- file row; NULL for entries with no file row\n  entity TEXT NOT NULL,                                 -- file_row|ds_record|perf|master:<table>|owner:<table>|link:<table>\n  record_key TEXT,"},{"oldText":"  reason TEXT, before_json TEXT, after_json TEXT,\n  PRIMARY KEY(batch_id, row_no)\n);","newText":"  reason TEXT, before_json TEXT, after_json TEXT\n);\nCREATE INDEX ix_import_batch_rows ON import_batch_rows(batch_id, row_no);"},{"oldText":"- `code`, `name` and `company` (STPL/SAP or a fixed value), plus the `kind`: `event` (dated records) or `snapshot` (stock-type, replaced per snapshot date).","newText":"- `code`, `name` and `company` (STPL/SAP or a fixed value). Every dataset in this plan is an `event` dataset (dated records). Snapshot-type data (Vehicle Stock) has no compliance column and feeds no CP, so it is deferred to TODOS.md."},{"oldText":"| Vehicle Stock | `company + VIN + snapshot_date` | Snapshot kind. Each upload replaces that snapshot date's records only. |","newText":"| Vehicle Stock | not in this plan | Snapshot data with no compliance column; feeds no CP. Deferred (TODOS.md). |"},{"oldText":"The field types are `key`, `event_date`, `location_code`, `emp_code`, `compliance:<name>` and `attribute`. Unmapped columns are dropped.","newText":"The field types are `key`, `event_date`, `location_code`, `emp_code`, `compliance:<name>` and `attribute`. Unmapped columns are dropped. A mapped `emp_code` takes precedence in attribution when it names an active employee who owns the CP on the event date. Otherwise the normal rule applies, and the preview reports the mismatch."},{"oldText":"6. Ownership columns (`Owner_Codes`) are **additive by default**. Owners in the file are added; existing owners not in the file stay. \"Replace owners\" is a separate, explicit option that closes the removed assignments with `valid_to=yesterday`, as `reconcile` already does.","newText":"6. Ownership columns (`Owner_Codes`) are **additive by default**. Owners in the file are added; existing owners not in the file stay. \"Replace owners\" is a separate, explicit option.\n   - Ownership changes are written to the legacy owner tables (`cp_owners`/`mp_owners`), the same path the UI uses. The batch then calls `assignment_service.reconcile(conn)` inside its own transaction, so the `after_request` reconcile finds nothing to change and never reverts the import.\n   - Removed owners are closed with `valid_to=yesterday`, as `reconcile` already does.\n   - An optional `Valid_From` column back-dates an assignment the batch newly opens. This is allowed only to a date with no overlapping owner, and is audited, so back-filled dataset months can be attributed.\n   - An optional `Primary` (Y/N) column sets `is_primary`. The same is available as an audited single action, `POST /api/cps/<id>/primary_owner` (`assign.manage`, DM-2)."},{"oldText":"| OD-DM2 | Change each `Report_*` query to load to a worksheet table (or export CSV) |","newText":"| OD-DM2 | Change each `Report_*` query to load to a worksheet table in a separate table-only workbook (or export one CSV per query) |"},{"oldText":"\"View records\" lists exactly the counted records |","newText":"\"View records\" lists every record with a `counted` flag, and the counted subset equals `perf.total` |"},{"oldText":"| OD-DM5 | Status (C/NC) of a derived monthly row | Reuse today's accumulated-row rule unchanged (pct_compliant ≥ 95 → C), marked provisional until Phase 2 scoring policy |","newText":"| OD-DM5 | How dataset-fed CPs show on dashboards. **Blocks DM-4.** Dashboards count rows (`COUNT(*)`), so a derived month with 480 of 500 records compliant (96 %) counts as one C row, and 470 of 500 (94 %) as one NC row | (a) keep today's row rule (pct_compliant ≥ 95 → C) and show the record-weighted % (Σ compliant ÷ Σ total) next to it for dataset-fed CPs; or (b) the owner sets a per-CP threshold. Recommended (a). No existing dashboard formula changes without this approval; T34 shows the owner how a 94 % month renders before DM-4 ships |"},{"oldText":"Each phase: `/verify` green before commit. No phase writes to `data/` during development or testing. Each phase is merged only after the owner sees its demo on synthetic data.","newText":"Each phase: `/verify` green before commit. No phase writes to `data/` during development or testing. Each phase is merged only after the owner sees its demo on synthetic data.\n\n**Delivery order** (CEO review: value first, one dataset first):\n\n1. **DM-0**: time-boxed to 1 week, on **one dataset first** (STPL GDR, the highest volume). MPCP supplies the exact Power Query (M) edit that loads `Report_STPL_GDR` into a table in a separate table-only workbook. **Hard gate:** the probe reports zero duplicate keys on the real file before any dataset work uses real data.\n2. **DM-1a, small patch, no engine**:\n   - fix the R5 bugs in place (row-3 start, blank-overwrite, unknown MP_Ref detach, silently dropped owner codes);\n   - add audit entries to the MP/CP imports;\n   - make `perf/import` and `perf/import_simple` atomic per file (one transaction through the extracted `_upsert_perf` + `check_write`).\n3. **DM-3**: it builds the engine core (`import_engine`, `import_readers`, batch tables, Import History) together with dataset records, for the one dataset.\n4. **DM-4**: derivation, after OD-DM3/4/5/14 are decided. The remaining datasets follow, one at a time, through their own DM-0 probe.\n5. **DM-1**: master upload on the engine (the five route wrappers).\n6. **DM-2**: relationship masters and the set-primary-owner action. Because derivation needs primaries, the set-primary-owner action and `Valid_From` ship with DM-4.\n7. **DM-5**: only after OD-DM1 is decided as on-prem. At that point it is compared with an on-prem extractor (TODOS.md).\n8. **DM-6**: last.\n\nMigration numbers follow delivery order:\n- `m0005_imports` and `m0006_datasets` ship with DM-3;\n- `m0007_perf_source` ships with DM-4;\n- `m0008_sources` ships with DM-5.\n\n**Performance acceptance (DM-3).**\n- A 200,000-row file previews and commits in ≤ 60 s on the development machine. The single write transaction is reported in the UI as \"import running\", so other writes wait instead of failing.\n- `import_batch_rows` stores entries only for outcomes other than `unchanged`. Unchanged rows are counted in `counts_json`, so log growth follows real changes, not file size."},{"oldText":"- A direct read-only connection from MPCP to the NAV SQL database would remove Excel from the loop entirely.","newText":"- **Alternative considered (CEO review): aggregate in Power Query.** One more query would group the records into company × location × CP × month totals, imported through a hardened `perf/import_simple`. That is about 1 week instead of about 8, but it gives up record-level drill-through and record history. The plan keeps the owner's stated row-level direction; the trade-off is shown at the approval gate.\n- A direct read-only connection from MPCP to the NAV SQL database would remove Excel from the loop entirely."},{"oldText":"**Recommendation: the hybrid, built in this order: engine + masters → dataset records → derivation → manual source refresh → optional schedule.**","newText":"**Recommendation: the hybrid, delivered in the order set in H (\"Delivery order\"): one dataset end-to-end first (DM-0 → DM-1a → DM-3 → DM-4), then master upload (DM-1, DM-2), then manual source refresh (DM-5, on-prem only), then the optional schedule (DM-6).**"}]} -->

### Phase 1 (CEO): Step 0

Methodology read: `autoplan-ceo-methodology-5PuxHj/methodology.md`, ranges 1-600, 601-1200, 1201-1800 and 1801-2224 (EOF, 2224 lines). Codex is not installed, so outside coverage is unavailable for every phase. Base branch: `main`. Review depth: implementation-ready, because the owner asked for a plan with files, DB changes and acceptance criteria.

**Landscape** (WebSearch; Aside is unavailable on Windows):
- The established pattern is stage-hash-merge: a business key plus a row hash, a preview before commit, and per-row error reporting. Sources: dev.to (idempotent bulk import), appmaster (staging vs direct), bc-website (stage-hash-merge), sqlservercentral (hash caveat).
- Layer 3: the step conventional write-ups miss here is **window-scoped missing-record detection**, because every MPCP source file is a date window (ReportRange), not a full extract.
- openpyxl reads worksheets, tables and pivot definitions, not the Power Pivot model. No source contradicts this, and the live file confirms 0 readable data rows.

**Pre-review audit:**
- `git log`: Phase 0/1 just landed (28b0ef0).
- One old stash on main (`8e28a0d`), unrelated.
- `origin/main` has no commits since 2026-11-01 touching `app.py`/`services/`, so nothing here is already done.
- Related deferrals in `TODOS.md`: scheduled daily backup (a dependency for DM-6 unattended refresh) and CI.
- No branch decisions recorded.

**Taste references:**
- Good: `services/submission_service.py` (single write path, explicit check order) and `database/backup.py` (byte-exact rollback with fault seams).
- Avoid: `app.py:952-1107` (copy-pasted importers that swallow per-row errors).

**0A Premise challenge**

| premise | claim | file:line receipt | verdict |
|---|---|---|---|
| P1 | ERP-derived compliance must reach MPCP without hand aggregation and without duplicates on re-upload | app.py:3037 (import_simple replaces/rejects same-month rows) | valid |
| P2 | "Upload the performance Excel" works with today's workbook | Master working for claude.xlsx: only sheet `Report Range`; data in `xl/model/item.data` [measured: zipfile listing] | **false as stated**: needs OD-DM2; DM-0 |
| P3 | The server can read a path on another user's PC | OS file semantics; single local process | false; plan D.1 states the boundary |
| P4 | FY, Performance Category and Warehouse masters exist | schema dump: no such tables; `masters` categories are unit/frequency/cp_source/location_type/emp_level | partly false; plan maps to real masters, invents none |
| P5 | A unique key can be chosen per dataset from source fields | Power Query M `Report_*`: per-company document numbers, VIN | valid with company in every key |
| P6 | INCREMENTAL mode is feasible | M code removes `timestamp`, `Last Date Modified` | not today; deferred (OD-DM11) |
| P7 | Existing imports can be reused as-is | app.py:834 (row-3 start), app.py:1089 (mp_id='' on unknown MP_Ref) | false; rewired onto the engine and fixed |

unverified=0.

Do-nothing cost:
- monthly hand aggregation continues;
- any re-upload through `/api/perf/import_simple` silently overwrites or rejects same-month rows;
- the unknown-MP_Ref detach bug stays live.

**0B Existing code leverage**: mapped in plan E ("Reused as-is"). The six import routes are the rebuild candidates. Refactoring each in place would keep six copies of the read/validate/commit logic. Wrapping them over one engine keeps their URLs and response shape (`_import_summary`, app.py:2483).

REALITY: premise-table pass 7 premises, unverified=0, P2/P3/P4/P6/P7 corrected in plan A.3/A.4/D.1 app.py:3037
REALITY: already-done pass origin/main has no commits since 2026-11-01 on app.py/services; import history is older Creator/import fixes only app.py:2491
REALITY: surface-check pass every named existing route verified by grep with line numbers (818, 952, 1066, 2006, 2491, 3037); new routes are proposals app.py:818
REALITY: binding-decisions pass no branch decisions recorded; plan honours Phase 1 contracts (single write path, soft delete, FY lock) services/submission_service.py:120
REALITY: numbers pass row counts [measured: read-only sqlite dump], file sizes [measured: ls/zipfile], efforts [estimated] services/submission_service.py:74
REALITY: deferred-asks pass no linked issue; owner asks not built now (INCREMENTAL, unattended schedule) listed with reasons in C.4 and H app.py:3037
REALITY: pr-count pass no ship-policy.json; one PR per wave, waves DM-1..DM-6 app.py:1
REALITY: transaction-semantics finding existing perf imports commit per row; plan requires one BEGIN IMMEDIATE per batch commit with fault-seam test T12 services/submission_service.py:203
REALITY: prior-art pass openpyxl read_only/data_only and defusedxml hardening are upstream-documented; adopt services/submission_service.py:1
REALITY: contract-assumptions pass write_result upsert key and perf_cache lock rechecked in current code services/submission_service.py:240
REALITY: dependency-fallback pass without OD-DM2 files DM-1/DM-2 still ship; DM-3+ wait for real files; without an on-prem host DM-5 is built but disabled app.py:1
REALITY: obligation-tiers pass must-ship DM-1..DM-4, next DM-5, deferred DM-6 and NAV connector app.py:1

**0C Dream state**
```
  CURRENT STATE                         THIS PLAN                                12-MONTH IDEAL
  Hand-aggregated monthly totals;  ---> One import engine: masters + row-level ---> ERP compliance flows in daily without
  six divergent importers; ERP          datasets with keys, preview, history,      Excel in the loop (read-only NAV feed),
  data trapped in an Excel Data         undo; derived perf; manual + registered    every NC traceable to its document,
  Model the server cannot read          file sources; drill-through to records     owners act on exception lists
```
The plan moves directly toward the ideal. The remaining gap is the NAV connector, a deferred decision.

**0D Alternatives** (auto-decided, P1):

| Option | What it is | Assessment | Effort |
|---|---|---|---|
| A (**chosen**) | Row-level datasets + derivation (this plan) | complete, auditable, enables drill-through | L |
| B | Power Query aggregates; upload monthly per-CP totals through a fixed perf import | smaller, but contradicts the owner's explicit row-level request and loses record history | S/M |
| C | Direct NAV SQL connector now | removes Excel, but needs a new driver, credentials and DBA approval | outside blast radius |

C is deferred to TODOS.

**0E Mode**: SELECTIVE EXPANSION (autoplan override). Planned changed files ≈ 12 [estimated].

**0F/0G Selective expansion.**

HOLD checks:
- Complexity: the plan has more than 8 files and 3 new services. One engine plus a thin source layer is already the minimum, so it is kept.
- DM-6 is optional.
- Invariants are kept: dashboards unchanged, nothing deleted, FY lock enforced.

10x: "every NC is one click from the document that caused it". E7 delivers most of it.

| # | Proposal | Effort | Decision | Principle / reasoning |
|---|---|---|---|---|
| E1 | Auto-read coverage window from the `ReportRange` table | S | ACCEPTED (already in C.5) | P1 |
| E2 | `tools/probe_dataset.py` read-only key/compliance-value probe for DM-0 | S | ACCEPTED | P2 blast radius, <1d; de-risks key choice before any write |
| E3 | Reconciliation check inside the commit | S | ACCEPTED | P1: catches derivation bugs before they reach dashboards |
| E4 | Direct read-only NAV SQL connector | XL | DEFERRED to TODOS.md | P3: new infra, credentials, DBA approval |
| E5 | Server-side Excel COM automation to refresh Power Query | L | SKIPPED | unattended server-side Office automation is unsupported by Microsoft and fragile |
| E6 | Email/notification on refresh failure | M | DEFERRED to TODOS.md | P3: no mail infrastructure |
| E7 | Drill-through from a derived perf row to its records | M | ACCEPTED (TASTE) | P1 vs P5: 3 files; high user value; surfaced at gate |

**0I Temporal interrogation**

Hour 1: `perf` stays the only thing dashboards read, and `write_result` is the only writer. Read `submission_service.py:120-268` and `assignment_service.reconcile`.

Hours 2-3: ambiguities to settle:
- `derive` skips the ownership check, requires `perf.import`, and is audited with the batch id.
- `record_key` is a JSON array of normalised strings, so `A|B` and `A`,`|B` cannot collide.

Hours 4-5: what will surprise the implementer:
- Excel serial dates vs strings;
- the NAV 1753 sentinel;
- `Text.Contains` filters dropping rows between files (handled by window-scoped missing flags);
- `after_request` reconcile running after an owner import.

Hours 6+: they will wish they had the fault seam (T12), the stale-preview guard (T13) and the formula-safe export helper shared with `/api/perf/export`.

Effort for DM-1..DM-5: human ≈ 8 weeks / CC+gstack ≈ 4.5 days [estimated].

<!-- autoplan-accepted:ceo -->
- One import engine serves master imports, dataset imports and source refreshes. The five import routes (`employees/import`, `mps/import_excel`, `cps/import_excel`, `perf/import`, `perf/import_simple`) keep their URLs and `_import_summary` response shape as wrappers. The Creator parser only adopts the hardened reader. Verify: existing 87 tests plus T6/T7/T9/T12/T13/T17.
- `tools/probe_dataset.py` is a read-only probe (E2) reporting duplicate keys and distinct compliance values, and writing nothing. Verify: T27, DB hashes unchanged.
- Every commit runs a reconciliation check inside its transaction (E3): file rows (entries with a `row_no`) equal new + updated + unchanged + reactivated + skipped + rejected, and for every (emp, CP, period) key the batch derived, the counted records equal the derived `perf.total`. Manual-row conflicts and locked-FY keys are excluded and listed. A mismatch fails and rolls back. Verify: T25.
- Derivation writes through `_upsert_perf`, a transaction-free helper extracted from `write_result`, inside the batch transaction. `write_result` behaviour is unchanged. Verify: T12 (DB hash unchanged after an injected fault) and the existing perf tests.
- Counting: total = C + NC, and compliant = C. Pending, excluded and unattributed records are not counted. No derived row is created for a zero-count key, and a derived row that drops to zero is removed (audited, restorable by Undo). Verify: T1, T4, T31.
- Attribution handles live data: the only owner if there is one, else the primary owner. The set-primary-owner action and `Valid_From` ship with DM-4, and the owner names the primaries before derivation runs on real data. Verify: T28.
- One guard (`assert_not_dataset_fed`) blocks every non-derivation write to dataset-fed CPs and derived rows. Verify: T30.
- Deactivated keys can return through an explicit `reactivated` preview outcome. Verify: T29.
- One migration per phase (m0005..m0008). Retention keeps mapped-columns CSVs only. A CP has at most one active dataset. The capability/route table governs `POLICY`. Verify: T21, T33.
- The legacy routes keep today's semantics, including `import_simple` same-month rows. DM-1 adds atomicity and history; DM-4 adds the guard and `source='import'`. Verify: T32, T30.
- Staff and management_viewer cannot read import history, row outcomes, or the missing/unattributed lists. Verify: T21.
- Manual-row conflicts are resolved by **Keep manual** or **Replace with derived** (`datasets.manage`, audited). A replacing dataset adopts old `dataset:*` rows. Verify: T23.
- Ownership imports write the legacy owner tables and call `reconcile` in the batch transaction. They support `Valid_From` back-dating and `Primary`; DM-2 adds the set-primary-owner action. Verify: T17, T28.
- `import_batch_rows` has a surrogate key, a nullable `row_no` and an `entity` column. Snapshot datasets are not in this plan. Tables are read by parsing `xl/tables/*.xml`. The size cap applies to the parts read. Verify: T19, T25, T27.
- Attribution is stored per (record, CP) in `ds_record_compliance.emp_id`. It is evaluated at event_date from `cp_assignments`. Unattributed pairs are listed, not counted, and do not block the commit. Verify: T1, T10.
- Commits: rejected rows are skipped and the rest commits. Duplicates block. Each commit re-classifies every row against the current DB and aborts with `preview_stale` on any difference. Previewed batches expire after 24 h. Verify: T6, T13.
- Undo: a dataset undo deactivates the records the batch created (never deletes them), reverses reactivations and missing flags, and recomputes perf. A master undo deactivates inserts by each table's flag (sector inserts cannot be undone), restores fields with a version snapshot, and reverts owners through the legacy tables plus `reconcile`. A later batch or any later edit to an entity the batch wrote blocks it. Verify: T16.
- File limits: 20 MB across the parts actually read (whole upload ≤ the 55 MB request cap), 200,000 rows, per-part limits. `xl/model/` and `customXml/` are never read. Verify: T19.
- Drill-through (E7): each derived perf row's "View records" lists every record behind it with a `counted` flag. The counted subset equals `perf.total`. Staff get 403 for another employee's row. Verify: T26.
- Window-scoped missing detection: records outside the file's coverage window are never flagged. Verify: T8.
- CEO review: the delivery order is DM-0 (one dataset, hard probe gate) → DM-1a patch (R5 fixes, atomic legacy perf imports) → DM-3 → DM-4 → DM-1 → DM-2 → DM-5 (only if on-prem) → DM-6. Verify: each phase's acceptance row.
- OD-DM5 dashboard weighting and OD-DM14 reviewed-month changes are blocking owner decisions; reviewed-month changes need a tick. Verify: T34, T35.
- The attribution rule is chosen per dataset (location / emp_code / cp_owner). Verify: T28.
- A 200k-row file commits in ≤ 60 s; batch rows are stored only for non-unchanged outcomes. Verify: T36.
<!-- /autoplan-accepted:ceo -->


<!-- AUTONOMOUS DECISION LOG -->
## Decision Audit Trail

| # | Phase | Decision | Classification | Principle | Rationale | Rejected |
|---|-------|----------|----------------|-----------|-----------|----------|
| 1 | CEO | Mode SELECTIVE EXPANSION | Mechanical | override | autoplan rule | other modes |
| 2 | CEO | Approach A: row-level datasets + derivation | Mechanical | P1 | owner's explicit direction, most complete | B totals-only, C NAV now |
| 3 | CEO | Accept E2 probe tool | Mechanical | P2 | blast radius, <1d | — |
| 4 | CEO | Accept E3 reconciliation in commit | Mechanical | P1 | catches derivation errors | — |
| 5 | CEO | Defer E4 NAV connector | Mechanical | P3 | new infra outside radius | build now |
| 6 | CEO | Skip E5 Excel COM refresh | Mechanical | P5 | unsupported, fragile | — |
| 7 | CEO | Defer E6 notifications | Mechanical | P3 | no mail infra | — |
| 8 | CEO | Accept E7 drill-through | Taste | P1 vs P5 | 3 files, high value | defer |
| 9 | CEO | Spec review: apply rounds 1-3 fixes (31 issues; round 3 checked by text match only) | Mechanical | P1 | correctness, each verified in code first | leave gaps |
| 10 | CEO | 0H documents approved (A), with "spec not re-verified" noted | Mechanical | P6 | Eng phase re-reviews the final plan | revise again |
| 11 | CEO | OD-DM5 becomes a blocking owner decision (dashboard weighting) | Mechanical | P1 | the row-counting dashboard misrepresents derived months | keep "provisional" |
| 12 | CEO | Add OD-DM14 reviewed-month change tick | Mechanical | P1 | refresh-time dependent values | auto-freeze (invents policy) |
| 13 | CEO | Delivery order: one dataset first; DM-1a patch; masters after derivation | Taste | P6 vs P1 | value first; keeps every requested requirement | DM-1 first |
| 14 | CEO | Attribution rule chosen per dataset | Mechanical | P1 | accountability differs by process | single CP-owner rule |
| 15 | CEO | Batch rows only for non-unchanged outcomes + 60 s benchmark | Mechanical | P3 | bounded log growth | store every row |
| 16 | CEO | Keep INSERT ONLY, FULL REPLACEMENT, master engine and undo (owner asked for them) | Taste | P1 vs P5 | CEO voice proposed cutting them; owner's Requirement A/B names them | cut |
| 17 | CEO | Keep row-level datasets; aggregate-in-Power-Query alternative shown at gate | Taste | owner direction | single voice; owner explicitly asked for row-level | switch to aggregate |
| 18 | CEO | DM-5 only after OD-DM1 on-prem; compare with extractor then | Mechanical | P3 | avoids building for an unusable host | build now |
| 19 | Design | Apply design-voice structural fixes as F.7 (mode before preview, hand-off, attention strip, import_running, labels, a11y) | Mechanical | P5 | structural gaps auto-fixed per design override | leave to implementer |
| 20 | Design | Skip gstack mockups in this run | Taste | P6 | need an interactive board choice; admin screens reuse existing components; HTML wireframes published instead | generate variants |
| 21 | Owner | Standard upload format C.0: report supplies Emp_Code, CP_Ref, Branch_Code, Sector_Code, Status; MPCP validates | User decision (14 Nov 2026) | owner | removes mapping, classification and attribution logic from MPCP | MPCP-side mapping |
| 22 | Design | New OD-DM18: reject rows whose Emp_Code does not own CP_Ref on Event_Date | Mechanical | P1 | keeps MP/CP assignments authoritative; owner can choose warn instead | accept silently |
| 23 | DX | Mode DX POLISH; persona = Power Query report owner + dept_admin | Mechanical | override/P6 | autoplan rule; owner decision C.0 | other personas |
| 24 | DX | TTHW target 30 min first dataset, 5 min later refreshes | Mechanical | P5 | internal integration; probe-first | 5 min first run |
| 25 | DX | Apply C.9 (probe w/o DB, exit codes, routes, error codes, env limits, owner_check) | Mechanical | P1/P5 | CAP4 + CAP6 fixes, in scope | leave to implementer |
| 26 | DX | Add tools/import_file.py --commit-if-clean | Taste | P5 vs scope | one small file on the same engine; aids DM-0 trials and tests | UI only |
| 27 | Eng | Scope accepted as-is; complexity gate tripped (5 new services, >8 files); structure: original arrangement with kind adapters (C.10 E16) | Mechanical | P2 / P5 | never reduce scope in autoplan; adapters hide table knowledge behind 4 calls | stage-by-stage pipeline |
| 28 | Eng | E1: keep the rollback journal; classify before BEGIN, large cache on the import connection | Taste | P5 vs P3 | `runner.py:91` refuses WAL; dept+master audit atomicity needs the rollback journal | enable WAL |
| 29 | Eng | E2: writes to master.db last before COMMIT | Mechanical | P1 | logins write master.db (`app.py:3901`) | lock master for the whole commit |
| 30 | Eng | E3/E4: `committing` marker in the department DB, CLI tools run alongside the app | Taste | P5 | no service credential exists for an HTTP path; one indexed read per write | CLI calls the app over HTTP |
| 31 | Eng | E5: `awaiting_review` is committable; enum gains `committing` | Mechanical | P5 | contradiction between C.9 and F.7.3 | — |
| 32 | Eng | E6/E7: stale basis (definition, links, locks, ownership, outcome digest); re-derive old and new keys | Mechanical | P1 | correctness on real refresh data | outcomes only |
| 33 | Eng | E8: held months apply record changes, hold the perf result | Taste | P5 vs P1 | `ds_records` always mirror the latest accepted file; one Re-derive action | keep record changes pending |
| 34 | Eng | E9: canonical keys and hashes, JSON-array key | Mechanical | P1 | xlsx/CSV type drift would duplicate or churn every record | raw concatenation |
| 35 | Eng | E10: former staff and closed CPs accepted with a warning when owner on date | Mechanical | P1 | history must load; OD-DM18 owner-on-date rule unchanged | reject inactive |
| 36 | Eng | E11-E13: one "clean" definition, ISO dates, truncated-file guard | Mechanical | P1 / P5 | unattended refresh safety | — |
| 37 | Eng | E14: per-dataset reviewed-month lag offered under OD-DM14 (owner decides) | Mechanical | P1 | refresh-time compliance settles within the longest threshold; no new scoring rule | fixed lag 1 |
| 38 | Eng | E15-E20: source flips to manual, perf-writer structural test, whole-FY delete guard, schema for decisions/conflicts/held/links, ownership rules | Mechanical | P1 / P2 | `_whole_fy_delete` (`app.py:1279`) bypassed the approved OD-DM7 guard | — |
| 39 | Eng | E21-E26: derivation cost, parse slots, XML hardening, Windows path checks, read scope by kind, CSV prefixes | Mechanical | P1 | security and performance in blast radius | — |
| 40 | Eng | Keep `undo_not_supported` for sector inserts; no `sectors.active` column | Mechanical | P5 | a new column needs filtering in every sector query | add column |
| 41 | Eng | OD-DM5 text: factual correction of today's status rule (two rules, `:36` and `:230`) | Mechanical | factual | no behaviour change; owner still decides | — |
| 42 | Eng | TODOS.md: add NAV connector / on-prem extractor, notifications, snapshot datasets, DESIGN.md | Mechanical | P3 | deferred scope from all phases recorded | drop |

### Phase 1 (CEO): dual voices

**CLAUDE SUBAGENT (CEO — strategic independence)** `[subagent-only]`. Input `ceo 12f476f2…` (snapshot `autoplan-ceo-40OG1r`), full read confirmed (574 lines).

| # | Severity | Finding | Disposition |
|---|---|---|---|
| 1 | Critical | Row-counting dashboard + 95 % rule misrepresents derived months | **Applied**: OD-DM5 is a blocking decision with options (a) a record-weighted view beside the row view, (b) a per-CP threshold. T34. No formula changes without approval |
| 2 | Critical | Aggregate-upstream / NAV-direct alternatives dismissed | **Taste (gate)**: the plan keeps the owner's row-level direction. Alternative A is written into I with its cost and loss; the NAV extractor is in TODOS |
| 3 | High | Build order puts infrastructure before value | **Applied** as a resequence: DM-0 on one dataset → DM-1a patch → DM-3 → DM-4 → DM-1 → DM-2 → DM-5 → DM-6. **Not applied:** cutting INSERT ONLY, FULL REPLACEMENT and master undo, because the owner asked for them (taste, gate) |
| 4 | High | No month close; past scores move with refresh time | **Applied**: OD-DM14 plus a preview listing reviewed-month changes, which need a tick. T35 |
| 5 | High | Coupling to NAV 2013 R2 / Power Query; keys unverified | **Applied**: `source_system` field, a hard probe gate in DM-0, and OD-DM15 (ERP migration question) |
| 6 | High | DM-0 underestimated | **Applied**: 1-week time-box, one dataset first (STPL GDR), MPCP supplies the exact M edit |
| 7 | Medium | Attribution premise | **Applied**: the rule is chosen per dataset (location / emp_code / cp_owner) |
| 8 | Medium | One big transaction; batch-row growth | **Applied**: T36, a 60 s benchmark, rows stored only for non-unchanged outcomes |
| 9 | Medium | Decision overload | **Applied**: the blocking subset is named (OD-DM2/3/4/5/14) |
| 10 | Medium | Substitution by Power BI on the same model | **Noted**: positioned as feeding MP/CP accountability; drill-through is the differentiator (taste #17) |
| 11 | Medium | DM-5 depends on undecided hosting | **Applied**: DM-5 runs only after OD-DM1 = on-prem |

**CODEX SAYS (CEO — strategy challenge):** unavailable. Codex CLI not installed (`CODEX_MODE: not_installed`). No outside process started. Install: `npm install -g @openai/codex`.

```
CEO DUAL VOICES — CONSENSUS TABLE:
  Dimension                           Claude  Codex  Consensus
  1. Premises valid?                   partly  N/A    N/A (single voice)
  2. Right problem to solve?           yes     N/A    N/A
  3. Scope calibration correct?        no      N/A    N/A
  4. Alternatives sufficiently explored? no    N/A    N/A
  5. Competitive/market risks covered? no      N/A    N/A
  6. 6-month trajectory sound?         partly  N/A    N/A
Outside voice unavailable: Consensus N/A in every row, never CONFIRMED.
```

### Phase 1 (CEO): Review Sections 1-11

**Current scope**:
- Mode: SELECTIVE EXPANSION (autoplan override).
- Accepted: E1, E2, E3, E7, the spec fixes, and the CEO-voice amendments in rows 11-15 and 18.
- Deferred: E4 (NAV connector / extractor), E6 (notifications), snapshot datasets (Vehicle Stock).
- Skipped: E5.
- Taste: rows 8, 13, 16, 17.

**Section 1: Architecture.**
```
             +------------------------- index.html (Data Manager sub-tabs, Reports drill-through) ----------------+
             |                                                                                                    |
   upload / source refresh                                                                              GET records
             v                                                                                                    v
   services/import_readers.py  -->  services/import_engine.py  -->  services/master_import.py  --> employees/mps/cps/locations/...
   (limits, xl/tables parse,         (map, validate, classify,     services/dataset_service.py --> ds_records, ds_record_compliance
    defusedxml, CSV)                  preview, stale re-check,             |                         ds_record_history
             ^                        commit, reconcile, audit)            v
   services/source_service.py                |                  submission_service._upsert_perf + check_write --> perf (+source)
   (allowlisted roots, stable copy)          v                             ^
             ^                        import_batches / import_batch_rows    |  write_result (unchanged behaviour)
   tools/probe_dataset.py (read-only)  audit_log (attached master)         Quick Entry / perf API / legacy imports (guarded)
                                                                    dashboards/analytics read perf only (unchanged)
```

Data-flow shadow paths for a dataset import (input → validate → transform → persist → output):
- **nil path** (no file): `file_type`.
- **empty path** (headers only): the preview shows 0 rows, and Commit is disabled.
- **error path**: a read failure gives `file_type` / `structure_changed`. A DB busy error gives `Busy` → "import running, retry". A fault mid-commit rolls back (T12).

State machine `import_batches.status`:
```
previewed --commit ok--> committed --undo--> rolled_back
    |  \--24h--> expired            \--(later batch or drift)--> undo refused, stays committed
    \--commit error / reconciliation mismatch / preview_stale--> failed (nothing written)
```
Invalid transitions are blocked in code: committing an expired batch (`preview_stale`), committing twice (status check inside the transaction), undoing a failed batch.

Coupling: the engine depends on `submission_service` through the extracted `_upsert_perf`/`check_write`. This is justified, because it is the single write path.

Scaling:
- At 10×, the file sizes (2M rows) exceed the 200k-row limit by design. Split by window.
- At 100×, not applicable for a single department.

Single points of failure: the single SQLite writer, and the owner's workbook.

Rollback posture: per phase, a restore of the pre-migration backup plus `git revert`. Per batch, Undo. **Findings: 2** (derivation through `write_result` broke atomicity → fixed; scaling budget → T36).

**Section 2: Error & Rescue Map.**

| Codepath | What can go wrong | Error class | Rescued? | Action | User sees |
|---|---|---|---|---|---|
| import_readers.read | zip bomb, too many rows, bad zip, wrong type | ApiError `file_too_large`/`file_type` | Y | reject before parse | message with the limit |
| import_readers.read | header renamed or missing | ApiError `structure_changed` | Y | fail the file | expected/found diff |
| engine.preview | unknown compliance value | ApiError `unknown_compliance_value` | Y | block commit | inline classify |
| engine.commit | DB busy | core.Busy | Y | 409, retry | "import running, retry" |
| engine.commit | preview stale | ApiError `preview_stale` | Y | abort, nothing written | re-preview button |
| engine.commit | reconciliation mismatch | ApiError `reconciliation_failed` (new) | Y | rollback, batch failed | counts that differ |
| engine.commit | locked FY row | ApiError `fy_locked` per row | Y | row rejected, rest commits | reason in the row table |
| source_service.refresh | share unreachable or access denied | OSError subclasses | Y | status `unavailable` + class | status badge + error |
| source_service.refresh | file being saved | size/mtime mismatch | Y | retry 3×, then `source_locked` | status + retry hint |
| source_service.refresh | path outside roots | ApiError `source_outside_roots` | Y | never opened | message |
| derive | manual-row conflict | conflict list | Y | listed, rest commits | Conflicts list |
| undo | later change | ApiError `batch_undo_blocked` | Y | refuse, name the cause | message |

GAP found and fixed: `reconciliation_failed` is missing from the `docs/errors.md` list. It is added as a pending Eng-phase item (code not yet in the plan's list). No catch-alls: the existing `after_request` reconcile `except Exception` is pre-existing and out of scope.

**Section 3: Security & Threat Model.**

| Threat | Likelihood | Impact | Mitigated? |
|---|---|---|---|
| Server-side path read of secrets (`secret.key`, `*.db`) via source registration | Medium | High | Yes: allowlisted roots, realpath before check, extension allowlist, master_admin only (T20) |
| XML attacks / zip bombs in xlsx | Medium | Medium | Yes: defusedxml (OD-DM10), part limits, ratio limit (T19) |
| CSV/formula injection on export | Medium | Medium | Yes: formula-safe export helper shared with `/api/perf/export` (T18) |
| Staff reading other employees' data via new routes | Medium | Medium | Yes after spec round 3: import history and lists gated; drill-through 403 (T21, T26) |
| Personal data (driver phone numbers) | High | Medium | Yes: mapped columns only, originals deleted (OD-DM12) |
| CSRF on new POST routes | Low | High | Yes: existing `auth_guard` synchronizer token covers all routes |
| Audit gaps | Low | Medium | Yes: every commit, undo, deactivate, recompute and resolve is audited atomically |

New dependency: defusedxml (well established, pure Python). **Findings: 1** (the staff read scope, fixed).

**Section 4: Data flow & interaction edge cases.**

| Interaction | Edge case | Handled? | How |
|---|---|---|---|
| Commit | double click | Y | status check inside the transaction; second commit → "already committed" |
| Commit | two admins on the same dataset | Y | stale re-check (T13) |
| Preview | user navigates away | Y | batch stays `previewed`, expires in 24 h |
| Refresh | file saved during read | Y | two-stat stability check (T15) |
| Upload | 0 data rows | Y | Commit disabled |
| Upload | 200k+ rows | Y | `file_too_large` |
| Undo | after a later UI edit | Y | drift check (round 3) |
| Classify inline | during a pending preview | Y | new version, preview re-run |

Async ordering: one invariant, "no key gets two active records and no derived total disagrees with its records". It holds because SQLite `BEGIN IMMEDIATE` serialises writers, and the re-classification runs inside the same transaction. T13 tests both orders with a pause seam. **Findings: 0 new.**

**Section 5: Code quality.**
- The duplicated importers (`app.py:952-1107`) are collapsed onto the engine.
- Shared helpers: `_upsert_perf`, `check_write`, the formula-safe export.
- Risk: `import_engine` must stay explicit (a step list, not a plugin framework). Master types are plain Python dicts of field specs, which keeps them clear without abstraction.
- **Findings: 1** (avoid a generic plugin system; the definitions are data, not classes).

**Section 6: Tests.** The diagram is the G table: T1-T36 cover each new flow, error path and permission. Gaps found:
- the T34 dashboard rendering assertion;
- the T35 reviewed-month change;
- the T36 benchmark.

All three were added.

Test-ambition tests:
- 2 am Friday test: T12 (a fault mid-commit leaves the DB unchanged).
- Hostile QA: T20 path traversal; T13 concurrent commit.
- Chaos: T15 file being saved.

Flakiness: T15 (timing) uses an injected stat seam, not sleeps. The test pyramid is mostly integration through the Flask test client, which is acceptable for this app. **Gaps: 3 → added.**

**Section 7: Performance.**
- The worst path is a 200k-row commit; T36 budgets it at ≤ 60 s.
- Indexes: `ux ds_records(dataset_id, record_key)` and `ix (dataset_id, period_key)`. The `ds_record_compliance` primary key covers the record-to-CP lookup. Eng will check whether derivation by (cp, period, emp) needs `ix_drc_cp_emp`.
- Memory: read-only streaming of rows.
- Classification is a dict lookup, so there are no N+1 queries.

**Findings: 1** (benchmark added).

**Section 8: Observability.**
- Every batch row records who, when, file hash, counts, duration and error.
- Source status badges.
- `/api/health` already reports assignment mismatches. Gap: health should show the last source refresh status and the count of failed batches in 24 h. Accepted as part of DM-5 (small; in blast radius).
- Runbook: the README gets an "Import failed / source unavailable" section.

**Gaps: 1 → accepted.**

**Section 9: Deployment & rollout.**
- Additive migrations per phase, dry-run on copies, pinned backup.
- Each phase is behind its own UI sub-tab and capability, so nothing is visible to roles without the capability.
- Old and new code: the legacy routes keep their URLs and shapes.
- Rollback: restore the pre-migration backup and revert.
- Post-deploy: run the probe and one synthetic import on a copy.

**Risks flagged: 1** (DM-1a changes legacy perf import semantics only in atomicity; T32).

**Section 10: Long-term trajectory.**
- Reversibility: 4/5, because the migrations are additive and the features sit behind capabilities. The `perf.source` column is permanent but harmless.
- Debt: ERP coupling (OD-DM15). The decision has been recorded.
- Platform potential: the engine plus definitions let new datasets arrive as configuration.
- Retrospective: the accepted cherry-picks hold up. E7 drill-through is the differentiator against BI substitution.

**Debt items: 2.**

**Section 11: Design & UX.** UI scope detected. The Design phase does the deep review. The CEO-level points:
- Information architecture: the Data Manager tab gets 4 new sub-tabs, which risks crowding. Design phase to decide grouping.
- State coverage: loading, empty, error, success and partial are each needed per sub-tab.
- Journey: upload → preview → confirm → result.
- Recommend running the Design phase (next).

**Findings: 1** (sub-tab crowding).

### Phase 1 (CEO): required outputs

**NOT in scope**:
- Deferred:
  - E4 NAV connector / on-prem extractor (new infra, credentials);
  - E6 notifications (no mail infra);
  - snapshot datasets (Vehicle Stock: no CP);
  - INCREMENTAL mode (no change indicator);
  - scheduled refresh until DM-5.
- Rejected: E5 Excel COM automation (unsupported, fragile).
- Taste kept for the gate: cutting INSERT ONLY, FULL REPLACEMENT and the master engine; the aggregate-in-Power-Query alternative.

**What already exists:**
- `write_result` (reused through `_upsert_perf` and `check_write`);
- `assignment_service.reconcile` (ownership imports);
- `audit_service.log_audit(conn=)` (atomic audit);
- `backup.create_backup` (FULL REPLACEMENT);
- `calendar_service` (period keys);
- `permission_service.POLICY` (route gating);
- `_import_summary` / `showImportResults` (result shape);
- the staff TEMP VIEW (scope);
- the soft-delete columns (`deleted_at`) on employees, MPs and CPs;
- the `masters` lookups;
- `tools/_cli.py` (probe and refresh CLIs);
- the `mpcp/upload_excel` Creator parser (reader only).

**Dream state delta:** after DM-0..DM-4, one ERP dataset flows into `perf` with drill-through; others follow as configuration. What remains is Excel in the loop until the extractor or NAV decision (E4).

**Failure Modes Registry**
```
  CODEPATH              | FAILURE MODE                  | RESCUED? | TEST? | USER SEES?          | LOGGED?
  ----------------------|-------------------------------|----------|-------|---------------------|--------
  engine.commit         | fault mid-commit              | Y        | T12   | batch failed        | Y
  engine.commit         | concurrent commit             | Y        | T13   | preview_stale       | Y
  derive                | wrong totals                  | Y        | T25   | batch failed        | Y
  derive                | dashboard misread (94% month) | Y (OD)   | T34   | weighted view       | n/a
  derive                | no primary owner              | Y        | T28   | unattributed list   | Y
  refresh               | old month changed silently    | Y        | T35   | tick required       | Y
  source_service        | share down / file locked      | Y        | T14/15| status + error      | Y
  undo                  | overwrites later edit         | Y        | T16   | batch_undo_blocked  | Y
  reader                | zip bomb / huge file          | Y        | T19   | file_too_large      | Y
  registration          | path traversal to secrets     | Y        | T20   | source_outside_roots| Y
```
CRITICAL GAPS remaining: 0. Every row is rescued, tested and visible.

```
  +====================================================================+
  |            MEGA PLAN REVIEW — COMPLETION SUMMARY                   |
  +====================================================================+
  | Mode selected        | SELECTIVE EXPANSION                         |
  | System Audit         | Data Model-only workbook; 6 importers w/ R5  |
  |                      | bugs; derive-through-write_result unsafe     |
  | Step 0               | approach A (row-level), E1/E2/E3/E7 accepted |
  | Section 1  (Arch)    | 2 issues found                              |
  | Section 2  (Errors)  | 12 error paths mapped, 1 GAP (code doc)     |
  | Section 3  (Security)| 1 issue found, 0 High severity open         |
  | Section 4  (Data/UX) | 8 edge cases mapped, 0 unhandled            |
  | Section 5  (Quality) | 1 issue found                               |
  | Section 6  (Tests)   | Diagram produced, 3 gaps (added)            |
  | Section 7  (Perf)    | 1 issue found                               |
  | Section 8  (Observ)  | 1 gap found (accepted)                      |
  | Section 9  (Deploy)  | 1 risk flagged                              |
  | Section 10 (Future)  | Reversibility: 4/5, debt items: 2           |
  | Section 11 (Design)  | 1 issue (sub-tab crowding → Design phase)   |
  +--------------------------------------------------------------------+
  | NOT in scope         | written (6 items)                           |
  | What already exists  | written                                     |
  | Dream state delta    | written                                     |
  | Error/rescue registry| 12 rows, 0 CRITICAL GAPS                    |
  | Failure modes        | 10 total, 0 CRITICAL GAPS                   |
  | TODOS.md updates     | 3 items proposed (written at gate)          |
  | Scope proposals      | 7 proposed, 4 accepted (EXP + SEL)          |
  | CEO plan             | written                                     |
  | Outside voice        | codex unavailable (not installed); native    |
  |                      | subagent completed                          |
  | Lake Score           | N/A (no scored 0D questions asked)          |
  | Diagrams produced    | 3 (architecture, state machine, failure reg) |
  | Stale diagrams found | 0                                           |
  | Unresolved decisions | 4 taste items for the gate (8,13,16,17)     |
  | Reality rows         | 12/12 rows, 0 unverified                    |
  +====================================================================+
```

### Phase 2 (Design) — review record

Methodology read: `autoplan-design-methodology-VOpwHW/methodology.md` ranges 1-600, 601-1200 and 1201-1577 (EOF). Mockups were not generated (decision 20). The page wireframes are published instead: https://claude.ai/artifact/6jy3wZtMP49nczGmm6WXTA.

**Step 0.**
- Initial design completeness: **3/10**. Section F listed screens and controls, but not the flow between steps, who can finish each step, or what the user sees while waiting, when blocked or after success.
- A 10 for this plan: every screen has a defined top-to-bottom order, every state (loading, empty, error, success, partial) is specified, every role knows who finishes a blocked import, and every label is fixed text.
- There is no DESIGN.md. `index.html` has a token set (`--surface`, `--text`, `--muted`, `--red`, `--amber`, `--green`, `--radius`, dark theme). The plan reuses those tokens, `confirmDestructive` and `showImportResults`.
- Existing patterns reused: the Data Manager sub-tabs (`index.html:709-716`), `apiFetch`, the Quick Entry lock banner, and the problem+json error display.

**Dual voices.**
- **CLAUDE SUBAGENT (design — independent review)** `[subagent-only]`: input `design 7372209b…`, full read confirmed (615 lines). Findings: 3 critical, 8 high, 9 medium. All are listed in the Decision Audit Trail as row 19 and applied as F.7.
- **CODEX SAYS (design — UX challenge):** unavailable (CLI not installed).

```
DESIGN OUTSIDE VOICES — LITMUS SCORECARD:
  Check                                    Claude  Codex  Consensus
  1. Brand unmistakable in first screen?   n/a*    N/A    N/A
  2. One strong visual anchor?             yes (preview blockers banner) N/A N/A
  3. Scannable by headlines only?          no → yes after F.7 order      N/A N/A
  4. Each section has one job?             no → yes (Dataset Setup split) N/A N/A
  5. Cards actually necessary?             yes (attention cards are the interaction) N/A N/A
  6. Motion improves hierarchy?            n/a (none planned)            N/A N/A
  7. Premium without decorative shadows?   yes (existing flat tokens)    N/A N/A
  Hard rejections triggered:               0                             N/A N/A
  * admin OPERATE screens inside an existing app shell; brand comes from the app header
```

Classifier: **OPERATE** (app UI). The App UI rules apply: dense but readable, utility copy, cards only as the interaction.

| Pass | Before | After | What changed / what remains |
|---|---|---|---|
| 1 Information architecture | 3 | 8 | Preview order defined (F.7.2). One linear flow per sub-tab. Dataset Setup moved out. Needs attention strip. Remaining: the final grouping of 7 Data Manager sub-tabs is visible only per capability; the owner sees it in the demo. |
| 2 Interaction states | 2 | 8 | Loading (long ops), empty states, Data Model-only error, blocked, awaiting review, committed / committed with exceptions, stale. Remaining: the exact empty-state copy for Import History filters. |
| 3 Journey | 3 | 8 | The dept head → admin hand-off is designed (Send for review → resume). Under C.0 the "fix the report" loop: rejected rows grouped by reason and downloadable for the Power Query owner. |
| 4 AI slop | 6 | 9 | No card grids, no hero. Utility copy. Labels fixed (outcome table, OD-DM5 labels). |
| 5 Design system | 4 | 7 | Uses the existing tokens and helpers. Two helpers extended (`confirmDestructive` reason/backupText; formula-safe CSV). Remaining: no DESIGN.md (recommend `/design-consultation` later; not blocking). |
| 6 Responsive & a11y | 1 | 8 | Desktop-first ≥ 1024 px. Tables scroll inside panels below 768 px, with a sticky key column. 44 px targets. Labels tied to row keys. Visible blocked-reason text. `aria-live`. Keyboard chips. Focus return. |
| 7 Unresolved decisions | — | — | Mode before preview: resolved. Hand-off: resolved. Held months: queue. Decisions persist: resolved. Calendar: AD with BS in brackets. Labels: table. Sources visibility: resolved. Busy timeout: `import_running` 409. Definitions editor: Dataset Setup form (C.0). Open: none blocking. |

Overall design score: **1/10 → 7/10** (lowest pass before and after).

**NOT in scope (design):**
- generated image mockups (decision 20);
- DESIGN.md / a design system (recommend `/design-consultation` separately);
- mobile-first layouts for these admin screens (desktop-first by decision in F.7.19).

**What already exists:**
- the `index.html` token set and dark theme;
- the Data Manager sub-tab pattern;
- `confirmDestructive` (`index.html:3318`), `showImportResults` (`index.html:6771`) and `apiFetch`;
- the Quick Entry lock banner;
- the CP edit modal (hosts the primary-owner star).

```
  +====================================================================+
  |         DESIGN PLAN REVIEW — COMPLETION SUMMARY                    |
  +====================================================================+
  | System Audit         | no DESIGN.md; tokens in index.html; UI scope: 5 sub-tabs + drill-through |
  | Step 0               | 3/10 initial; all 7 dimensions                |
  | Pass 1  (Info Arch)  | 3/10 → 8/10 after fixes                      |
  | Pass 2  (States)     | 2/10 → 8/10 after fixes                      |
  | Pass 3  (Journey)    | 3/10 → 8/10 after fixes                      |
  | Pass 4  (AI Slop)    | 6/10 → 9/10 after fixes                      |
  | Pass 5  (Design Sys) | 4/10 → 7/10 after fixes                      |
  | Pass 6  (Responsive) | 1/10 → 8/10 after fixes                      |
  | Pass 7  (Decisions)  | 10 resolved, 0 deferred                      |
  +--------------------------------------------------------------------+
  | NOT in scope         | written (3 items)                            |
  | What already exists  | written                                      |
  | TODOS.md updates     | 1 item proposed (DESIGN.md via /design-consultation) |
  | Approved Mockups     | 0 generated (HTML wireframes published)      |
  | Decisions made       | 21 added to plan (F.7 items 1-19, C.0 UI effects) |
  | Decisions deferred   | 0                                            |
  | Overall design score | 1/10 → 7/10                                  |
  +====================================================================+
```

<!-- autoplan-accepted:design -->
- F.7 is the binding UI specification:
  - mode chosen before preview;
  - preview order: Blocks commit, Needs your decision, Effect on results, counts, paginated rows;
  - Send for review hand-off (`awaiting_review`, expiry paused up to 7 days, admin badge);
  - Needs attention strip (Missing, Rejected rows to fix in the report, Conflicts, Held months, Awaiting review);
  - `import_running` (409) for other writers during a commit;
  - decisions persist across re-preview;
  - Dataset Setup wizard in its own sub-tab;
  - the Data Model-only message and the empty states;
  - result panel with score impact and Undo;
  - OD-DM5 labels;
  - AD dates with BS in brackets;
  - the outcome label table;
  - template layout and header detection;
  - the primary-owner star;
  - drill-through columns and footer;
  - accessibility rules;
  - sub-tab visibility by capability;
  - responsive behaviour.

  Verify: T34, T37, T38, T39, T40 and the listed browser checks.
- `showImportResults` stays only for the legacy routes, with a formula-safe CSV. `confirmDestructive` gains `reasonRequired` and `backupText`. Verify: T18.
- External Sources is visible to `perf.import` holders for refresh; management actions need `sources.manage`. Verify: T21.
- Owner decision (14 Nov 2026), C.0: the report supplies `Emp_Code`, `CP_Ref`, `Branch_Code`, `Sector_Code`, `Status` and the other standard columns, and MPCP validates them. This **supersedes** the CEO-phase obligations on per-dataset attribution rules, primary owners for attribution, `ds_record_compliance.emp_id` and classification maps. Each record now carries one CP, employee and status (`ds_records.cp_id/emp_id/status`). Verify: T11, T27, T28, T41.
<!-- /autoplan-accepted:design -->

### Phase 2.5 (DX) — review record

Methodology read: `autoplan-dx-methodology-o7iCOR/methodology.md` ranges 1-600, 601-1200 and 1201-1871 (EOF).

**Setup.**
- Mode: **DX POLISH** (override).
- Product type: **data-integration surface of an internal app.** It covers:
  - the standard report format (C.0);
  - the import API and routes;
  - the CLIs (`probe_dataset`, `import_file`, `refresh_source`);
  - operator docs.
- Web research was not run for this phase. Benchmarks are reference knowledge, labelled as such.

**Developer persona** (auto-decided, P6; evidence: owner's 14 Nov decision, README audience):
```
TARGET DEVELOPER PERSONA
========================
Who:       The Power Query report owner (logistics analyst) who adapts Report_* queries, plus the
           MPCP dept_admin who sets up the dataset and runs the first import
Context:   Monthly/periodic: change a query, export, upload, fix rejected rows, re-upload
Tolerance: One working session (~1-2 h) for the first dataset; minutes for each later refresh
Expects:   A copy-paste M snippet, a column list, a check they can run before uploading,
           and rejected rows that say exactly what to fix in the report
```

**Empathy narrative (first person, predicted where marked).**

"I add Emp_Code, CP_Ref, Branch_Code and Sector_Code to the GDR query, the way the owner decided. Before the DX fixes I had nothing to copy from: 'MPCP supplies the M steps' named no file (observed in the plan). The probe needed a dataset that would not exist until DM-3 (observed), so I could not check my file. My first upload would probably reject every row for an employee who took over the CP last month, because their ownership starts today (predicted from live data: one assignment has `valid_from` 2026-11-14). Then I'd see 'not owner' with no way to fix it until DM-2 (observed).

After the fixes I copy `docs/powerquery/Report_STPL_GDR.m` and run `python tools/probe_dataset.py --definition docs/datasets/stpl_gdr.json --strict`. I get exit 3 and a list: 14 rows not owner on date, earliest 2026-04-01, and 4 rows with unknown branch KTM. I back-date one ownership, fix KTM, re-run and get exit 0. Then I upload."

**Competitive benchmark (reference knowledge, not measured).**

| Tool | Start → result | Time + evidence type | DX choice |
|---|---|---|---|
| Power BI dataflow refresh | query exists → refreshed dataset | minutes (reported, typical) | schema-on-read, errors per column |
| Generic CSV importer (Flatfile-style) | file → mapped preview | ~5 min (reported) | column mapping UI, row errors with fixes |
| **MPCP before review** | report change → first clean preview | not reachable: Data Model unreadable, probe blocked until DM-3 (observed in plan) | — |
| **MPCP after review** | M steps applied → probe exit 0 → first preview | target ≤ 30 min of owner time for the first dataset (estimated); later refreshes ≤ 5 min | fixed C.0 format, offline probe, reason-coded rejects |

**TTHW target** (auto-decided, P5): first clean preview of a real report within **30 minutes** of applying the supplied M steps (Competitive for an internal integration). Later refreshes take under 5 minutes.

**Magical moment** (lowest-effort vehicle, P5): the probe's `--strict` output turns a raw report into a fix list (`not_owner_on_date: EMP-118 × 14, earliest 2026-04-01`). The next run prints exit 0, and the first preview shows "Effect on results: 42 employee-months". No new feature is needed beyond C.9.

**Developer journey map (after fixes).**
```
STAGE           | DEVELOPER DOES                                   | FRICTION POINTS                         | STATUS
----------------|--------------------------------------------------|-----------------------------------------|-------
1. Discover     | reads docs/datasets.md, downloads Expected columns | M steps had no path                    | fixed (docs/powerquery/*.m)
2. Install      | pastes M steps, loads to a table-only workbook   | Data Model-only workbook unreadable     | fixed (message + link)
3. Hello World  | runs probe --strict with a definition file       | probe needed DM-3 tables; no exit code  | fixed (C.9 probe)
4. Real Usage   | uploads, previews, confirms                      | owner-on-date rejects history           | fixed (DM-4 back-date route, owner_gaps)
5. Debug        | reads rejected-rows CSV with reason codes + fix  | free-text reasons; missing codes        | fixed (reason codes, error table)
6. Upgrade      | edits the query; header check catches drift      | structure_changed lacked fix link       | fixed (links to M steps/columns)
```

**First-time developer report.**
```
Persona: Power Query report owner
T+0:00  Opens docs/datasets.md; downloads Expected columns CSV for STPL_GDR.
T+0:10  Pastes Report_STPL_GDR.m; loads the result to a table-only workbook.
T+0:20  Runs probe --strict: exit 3; 14 not_owner_on_date (earliest 2026-04-01), 4 unknown_branch KTM.
T+0:25  Admin back-dates one ownership (DM-4 route); report changes KTM to an existing code.
T+0:30  Probe exit 0. Upload → preview shows the effect on results. Confirm.
```

**Dual voices.**
- **CLAUDE SUBAGENT (DX — independent review)** `[subagent-only]`: input `dx 42927148…`, full read confirmed (816 lines). It found 1 critical (CAP4), 10 high and 14 medium findings; all were applied in C.9 and decision rows 23-26.
- **CODEX SAYS (DX — developer experience challenge):** unavailable (not installed).

```
DX DUAL VOICES — CONSENSUS TABLE:
  Dimension                           Claude  Codex  Consensus
  1. Getting started < 5 min?          no→target 30 min first dataset  N/A  N/A
  2. API/CLI naming guessable?         partial→fixed                   N/A  N/A
  3. Error messages actionable?        CAP4→fixed                      N/A  N/A
  4. Docs findable & complete?         no→fixed (operator docs)        N/A  N/A
  5. Upgrade path safe?                yes (header check, versions)    N/A  N/A
  6. Dev environment friction-free?    partial→fixed (CLIs, env vars)  N/A  N/A
Outside voice unavailable: Consensus N/A, never CONFIRMED.
```

**Error path matrix (agent-ready-v1, after fixes).**
```
Path                         | Class      | what | fix  | recovery | code | context | trace | redaction | channel | Cap
refresh_source (needs_review)| status     | pass | pass | pass     | pass | pass    | N/A   | pass      | pass (exit 3, was 0) | none (was CAP4)
POST commit after timeout    | conflict   | pass | pass | pass     | pass | pass    | N/A   | pass      | pass (problem+json) | none (was CAP6)
rejected row (not owner)     | validation | pass | pass | N/A      | pass | pass    | N/A   | pass      | pass (CSV + UI)     | none (was CAP6)
reconciliation mismatch      | unexpected | pass | pass | pass     | pass | pass    | pass (request id) | pass | pass | none (was CAP6)
```

**DX scorecard.**
```
+====================================================================+
|              DX PLAN REVIEW — SCORECARD                             |
+====================================================================+
| Dimension            | Score  | Prior  | Trend  |
| Getting Started      | 8/10   | 4/10   | ↑      |
| API/CLI/SDK          | 8/10   | 5/10   | ↑      |
| Error Messages       | 8/10   | 4/10   | ↑ (CAP4 cleared) |
| Documentation        | 7/10   | 5/10   | ↑      |
| Upgrade Path         | 7/10   | 6/10   | ↑      |
| Dev Environment      | 7/10   | 5/10   | ↑      |
| Community            | 5/10   | 5/10   | =  (internal app; owner + admin only) |
| DX Measurement       | 6/10   | 3/10   | ↑ (probe/preview timing logged per batch) |
+--------------------------------------------------------------------+
| TTHW                 | ≤30 min first dataset (est.) | not reachable |
| Competitive Rank     | Competitive (internal integration)          |
| Magical Moment       | designed via probe --strict fix list        |
| Product Type         | data-integration surface (format + CLI + API)|
| Mode                 | POLISH                                      |
| Overall DX           | 7/10   | 4/10   | ↑      |
+====================================================================+
| Zero Friction: covered · Learn by Doing: covered (M file, sample definition) ·
| Fight Uncertainty: covered (reason codes, exit codes) · Opinionated + Escape Hatches: covered (env limits, owner_check) ·
| Code in Context: covered (real GDR example) · Magical Moments: covered · Agents Are Users: covered (--json, exit codes, --yes)
+====================================================================+
```

**DX implementation checklist.**
```
[ ] First clean preview ≤ 30 min after applying the supplied M steps (measure at DM-0)
[ ] docs/powerquery/Report_STPL_GDR.m and docs/datasets/stpl_gdr.json shipped with DM-0
[ ] probe_dataset.py: definition file, read-only DB, --strict exit 3, --json shape
[ ] import_file.py and refresh_source.py: exit codes 0/1/2/3 and a --json status line
[ ] every new error code in docs/errors.md with fix text, and the request id in the body
[ ] rejected-rows CSV: reason_code + fix columns; no unkept columns
[ ] MPCP_* limit env vars documented with defaults
[ ] docs/datasets.md (DM-3) and docs/sources.md (DM-5)
```

**NOT in scope (DX):** a public API or SDK; a community channel (internal app); telemetry beyond per-batch timings.
**What already exists:** `tools/_cli.py` contract (exit codes, `--yes`, `--json`), `services/errors.py` problem+json with doc anchors, `docs/errors.md`, the request-id traceback logging (`app.py:346`).

<!-- autoplan-accepted:dx -->
- C.9 is the binding interface contract:
  - the probe runs before DM-3 from a definition file, read-only, with exit codes 0/3/1/2 (DM-0 gate);
  - `docs/datasets/stpl_gdr.json` and `docs/powerquery/Report_STPL_GDR.m` ship with DM-0;
  - tools are invoked as `python tools/<name>.py`;
  - `tools/import_file.py` with `--commit-if-clean`;
  - `refresh_source` exit codes per status (CAP4 fix);
  - one set of status enums;
  - the kind slugs;
  - pagination parameters;
  - rejected-row reason codes with a fix column;
  - the new error codes with fix, side effects and request id; idempotent commit;
  - limits configurable through `MPCP_*` env vars;
  - the per-dataset `owner_check: reject|warn`;
  - operator docs `docs/datasets.md` (DM-3) and `docs/sources.md` (DM-5).

  Verify: T27, T42, T43.
- The route table gains repreview, decisions, submit_review, pending-review count, record deactivation (`/records/deactivate`, separate from dataset deactivation), held-month re-derive, conflict release, the CSV downloads and the DM-4 ownership back-dating route. Each gets a `POLICY` entry. Verify: T21.
- The H table follows the delivery order: `m0005` and `m0006` with DM-3; DM-1 depends on DM-3. Verify: T33.
- **Superseded earlier obligations (C.0 / C.9 win; do not build the old forms):**
  - CEO "Attribution handles live data: the only owner … else the primary owner";
  - CEO "Attribution is stored per (record, CP) in `ds_record_compliance.emp_id` … Unattributed pairs";
  - CEO "The attribution rule is chosen per dataset";
  - CEO probe "distinct compliance values";
  - Design "Dataset Setup wizard" (it is a form, F.7 item 7);
  - the error code `unknown_compliance_value` (now `invalid_status`).
<!-- /autoplan-accepted:dx -->

### Phase 3 (Eng) — review record

Methodology read: `autoplan-eng-methodology-LOc0Cp/methodology.md` ranges 1-600, 601-1200, 1201-1800 and 1801-2110 (EOF). Snapshot: `autoplan-eng-G9VRZI` (INPUT eng 24674893…).

**Step 0: scope challenge.**
- **What already exists for each sub-problem:**
  - the single perf write path: `write_result`, `submission_service.py:120-267`;
  - transactions: `core.immediate`, `database/core.py:39-57`;
  - audit: `log_audit(conn=…)`, `audit_service.py:38`;
  - effective-dated ownership: `assignment_service.reconcile`, `:33`;
  - migrations with backups: `database/runner.py`;
  - CLI contract: `tools/_cli.py`;
  - problem+json errors.

  The plan reuses all of them (section E "Reused as-is").
- **Minimum change.** The delivery order already ships one dataset end to end first. Nothing further can be cut without breaking the owner's stated requirements (row-level history, modes, undo, master upload). Scope accepted as-is (autoplan override: never reduce).
- **Complexity:**
  - new services: `import_engine`, `import_readers`, `master_import`, `dataset_service`, `source_service`, so 5 [counted from the plan];
  - new tools: 3;
  - changed files: `app.py`, `index.html`, `submission_service.py`, `permission_service.py`, `config.py`, `tools/_cli.py`, `docs/*`, plus 4 migrations;
  - total: ≥ 8 files and ≥ 2 new services, so the gate trips.

  Structure question (`plan-eng-review-structure`), auto-decided: **Original arrangement** with the E16 kind-adapter interface. A smaller arrangement (merging `master_import` into `import_engine`) would put every table's knowledge into one module. Pending remedies not decided here: none.
- **Search.** Not run in this phase. The patterns (SQLite rollback-journal locking, zip/XML hardening) are taken from documented SQLite/openpyxl behaviour, in-distribution knowledge, labelled **[Layer 1]**.
- **TODOS cross-reference.** `TODOS.md` (Phase 0/1 review) has nothing that blocks this plan. Four new items were added from this plan's deferred scope (decision 42).
- **Distribution.** No new artifact is published; tools run from the repo as `python tools/<name>.py`.

**Premise table.**

| # | Premise | Receipt | Verdict |
|---|---|---|---|
| 1 | Department and master DBs use the rollback journal and a 2 MB cache | read-only `PRAGMA journal_mode`/`cache_size` on `data/logistics.db`, `data/master.db` → `delete`, `-2000` | true [measured] |
| 2 | WAL is refused by the migration runner | `database/runner.py:91` | true |
| 3 | `core.immediate` commits any pending transaction | `database/core.py:43` | true |
| 4 | `write_result` upserts on `(emp_id, cp_id, period_key)` | `submission_service.py:244` | true |
| 5 | `update_cache` runs `COUNT(*)` per call | `submission_service.py:74-79` | true |
| 6 | Today's status rule is "pct ≥ 95" | `submission_service.py:230` (add mode) vs `:36` `calc_status` (first entry, replace) | **partly false**, corrected in OD-DM5 |
| 7 | `after_request` runs `reconcile` after every successful write | `app.py:303-320` | true |
| 8 | Staff see `perf` through a TEMP VIEW | `app.py:180` | true |
| 9 | Flask runs threaded, single process with app lock | `app.py:5183`, `tools/_cli.py:72` | true |
| 10 | `migrate.py`/`restore.py` refuse while the app runs | `tools/migrate.py:38`, `tools/restore.py:20` | true |
| 11 | The guard list covers every perf delete | `app.py:1279` `_whole_fy_delete` is called by `:1303`, `:1337`, `:3009` and was not listed | **false**, fixed by E18 |
| 12 | Logins write master.db | `app.py:3901-3909` | true |
| 13 | `reconcile` reads `cp_owners` only | `assignment_service.py:22-25` (UNION `emp_cps`) | **false**, fixed by E20 |
| 14 | Existing tests number 87 | 70 test functions + parametrize expansions (+2, +15) in `tests/test_phase1.py` | true [measured: static count; re-measure with `pytest --collect-only` before gate] |
| 15 | `tools/migrate.py --dry-run` exists | `tools/migrate.py:13` | true |
| 16 | Named routes exist (`/api/perf/quick`, `/api/perf/<pid>`, `bulk_delete`, analytics) | `app.py:1400`, `:2527`, `:2986`, `:3241`, `:3278` | true |
| 17 | No newer base commits touch the plan's files | `git log origin/main` (head `17a9dc7`, already merged) | true |

unverified=0.

```
REALITY: premise-table finding 17 premises, 3 false/partly false (status rule, whole-FY delete guard, reconcile tables), unverified=0 services/submission_service.py:36
REALITY: already-done pass origin/main head 17a9dc7 already in this branch; no newer commits to app.py/services/database app.py:1
REALITY: surface-check finding routes and CLI flags verified; _whole_fy_delete routes missing from the guard (E18); _cli has no exit-3 helper (E30) app.py:1279
REALITY: binding-decisions pass owner decisions OD-DM2/3/4/17 (C.0) respected; no superseded default reintroduced; decision log empty for branch MPCP_DATA_MANAGEMENT_PLAN.md:855
REALITY: numbers finding test count re-derived 87 [measured]; 60 s / 200k budget and 30 min TTHW stay [estimated], re-measure in T36 and at DM-0 tests/test_phase1.py:1
REALITY: deferred-asks pass no linked issue; the owner's prompt requests are mapped in A-I, deferrals in NOT in scope MPCP_DATA_MANAGEMENT_PLAN.md:213
REALITY: pr-count pass no .gstack/ship-policy.json, so one PR per phase (DM-0..DM-6, 7 PRs as in H); each phase merges after an owner demo MPCP_DATA_MANAGEMENT_PLAN.md:810
REALITY: transaction-semantics finding long BEGIN IMMEDIATE in rollback-journal mode blocks readers on spill; master attach locks logins (E1, E2) database/core.py:43
```

**Dual voices.**
- **CLAUDE SUBAGENT (eng — independent review)** `[subagent-only]`: input `eng 24674893…`, full read confirmed (961 lines). It found 10 high, 12 medium and 7 low findings (H1-H10, M1-M12, L1-L7). All were applied in C.10 except the `sectors.active` column (decision 40).
- **CODEX SAYS (eng — architecture challenge):** unavailable (`codex` not installed).

```
ENG DUAL VOICES — CONSENSUS TABLE:
  Dimension                           Claude  Codex  Consensus
  1. Architecture sound?               yes, with locking fixes (H1-H4)   N/A  N/A
  2. Test coverage sufficient?         no → T44-T54 added                N/A  N/A
  3. Perf risks + budget/bench named?  budget named (T36); reader latency added  N/A  N/A
  4. Security threats covered?         mostly → E23-E25                  N/A  N/A
  5. Error paths handled?              gaps → E3-E5, E13                 N/A  N/A
  6. Deployment risk manageable?       yes (additive migrations, per-phase backups)  N/A  N/A
Outside voice unavailable: Consensus N/A, never CONFIRMED.
Single-voice critical findings flagged: H1 (reader blocking), H3 (cross-process marker), H6 (schema gaps).
```

**Section 1: Architecture.**

```
                         Browser (index.html Data Manager sub-tabs)
                                      │ apiFetch (problem+json)
   Task Scheduler ──► tools/refresh_source.py ─┐          │
   operator ───────► tools/import_file.py ─────┤          ▼
   owner ──────────► tools/probe_dataset.py    │   app.py routes ── before_request: POLICY + import_running check (E3)
                       (read-only, no engine)  │          │
                                               ▼          ▼
                                   services/import_engine.py  (batch lifecycle, limits, marker, stale basis,
                                        │        │            reconciliation, audit, undo bookkeeping)
                         ┌──────────────┘        └───────────────┐
                         ▼                                       ▼
          import_readers.py (xlsx/csv,              kind adapters: parse_row / classify / apply / undo
          defusedxml, streamed limits)                ├── master_import.py ──► employees, mps, cps, locations,
                                                      │                        sectors, roles, cp_owners+emp_cps
                                                      │                        └─► assignment_service.reconcile
                                                      └── dataset_service.py ─► ds_records, ds_record_history,
                                                                                ds_cp_links, ds_held, ds_conflicts
                                                                                └─► derivation ─► submission_service
                                                                                    ._upsert_perf (+ check_write for
                                                                                    legacy) ─► perf (source column)
          source_service.py (DM-5): allowlisted path → stable copy → same engine
          audit_service.log_audit(conn) ──► master.audit_log (written last, E2)
          dashboards / analytics ──► perf (unchanged reads) ; drill-through ──► ds_records ⋈ perf view
```

- **Design twice.**
  - Shape A (plan before review): a stage pipeline, read → map → validate → classify → preview → commit → audit, in `import_engine`, where every stage knows every kind's tables. This is temporal decomposition.
  - Shape B (adopted, E16): the engine owns the batch lifecycle, and each kind adapter owns its tables behind 4 calls. B hides more behind a smaller surface: adding a master kind is one adapter, with no edits across stages.
- **Red flags:**
  - (5) split ownership of `perf` writes across 6 sites → E17 structural allowlist test;
  - (8) hand-synced status enums and kind slugs between C.9 and the DDL comments → one Python constant module used by the DDL CHECK and the routes, plus the DDL comments fixed;
  - (2) leakage of the CP→dataset link inside `definition_json` → `ds_cp_links` (E19).

  No pass-through or importable-internals flags were found in the proposed module set.
- **Production failure per new path:**
  - a commit during dashboard use (E1);
  - a scheduled refresh that runs while an admin commits (E3);
  - a truncated Power Query export (E13);
  - a share that is unreachable (D.3, existing `unavailable` status).

Findings (most severe first):
- [CRITICAL] (confidence: 9/10) `database/core.py:43` + read-only `PRAGMA journal_mode=delete`. A 60 s `BEGIN IMMEDIATE` spills the 2 MB cache and blocks readers → E1. *Accepted (decision 28, taste).*
- [CRITICAL] (confidence: 8/10) `tools/_cli.py:72` vs D.5. The scheduled refresh is a second process, and an in-process `import_running` flag cannot see it → E3/E4. *Accepted (decision 30, taste).*
- [CRITICAL] (confidence: 9/10) `app.py:1279` `_whole_fy_delete` (routes `:1303`, `:1337`, `:3009`) deletes perf rows outside the OD-DM7 guard → E18. *Accepted (decision 38).*
- [INFORMATIONAL] (confidence: 8/10) `app.py:3901` logins write master.db; a master lock held for the whole commit blocks logins → E2. *Accepted (29).*
- [INFORMATIONAL] (confidence: 8/10) `MPCP_DATA_MANAGEMENT_PLAN.md` C.9 vs F.7.3: `awaiting_review` was not committable → E5. *Accepted (31).*
- [INFORMATIONAL] (confidence: 7/10) temporal decomposition of `import_engine` → E16. *Accepted (27).*

Dispositions: all accepted per decisions 27-31 and 38.

**Section 2: Code quality.**
- [CRITICAL] (confidence: 8/10) The plan has no schema for decisions, conflicts, held months or CP links (C.7, F.7.4, F.7.6), so the routes promised in F have nowhere to store state → E19. *Accepted (38).*
- [INFORMATIONAL] (confidence: 9/10) `submission_service.py:36` vs `:230`: OD-DM5 described a single "≥ 95" rule where two exist → factual correction. *Accepted (41).*
- [INFORMATIONAL] (confidence: 9/10) `assignment_service.py:22-25`: owner edits must touch `emp_cps` as well as `cp_owners` → E20. *Accepted (38).*
- [INFORMATIONAL] (confidence: 8/10) Stale post-C.0 text: "mapped columns", "event_date must map", "unattributed", the DDL enum and kind comments, `dd/mm/yyyy` → replaced. *Accepted (L1).*
- [INFORMATIONAL] (confidence: 8/10) `tools/_cli.py:60-69`: `fail()` always exits 1, so exit codes 2 and 3 need helpers → E30. *Accepted.*
- [INFORMATIONAL] (confidence: 7/10) The `_upsert_perf` extraction is listed in DM-4 but used in DM-1a → moved to DM-1a (E30). *Accepted.*
- **Shared code.** `_upsert_perf` and `check_write` have two verified callers: `write_result`, `submission_service.py:120`, and the legacy routes `app.py:2491`/`:3037` through `write_result`. They also have one proposed caller, derivation, labelled as an assumption.
  - Estimated implementation lines: about 60 moved (counted on both sides), about 15 added, so roughly zero net.
  - Blast radius: every perf write. That is covered by the existing perf tests plus T12 and T32.

Dispositions: all accepted.

**Section 3: Tests.** Framework: pytest (`tests/conftest.py`, `tests/test_phase0.py`, `tests/test_phase1.py`; 87 collected [static count]).

```
CODE PATHS                                                   USER FLOWS
[+] import_engine (batch lifecycle)                           [+] Dataset upload → preview → confirm
  ├── limits / file type ............ [GAP→T19]                  ├── [GAP] [→E2E] mode change re-previews (T37, browse)
  ├── committing CAS / marker ....... [GAP→T44,T45]              ├── [GAP] [→E2E] Send for review → admin resumes (T38)
  ├── stale basis + digest .......... [GAP→T13,T40]              ├── [GAP] double-click Confirm (T45)
  ├── reconciliation ................ [GAP→T25,T47]              └── [GAP] commit while dashboards load (T36)
  └── undo (dataset/master) ......... [GAP→T16]                [+] Master upload
[+] import_readers                                               ├── [GAP] [→E2E] sensitive change ticks (T17, browse)
  ├── xl/tables → sheet via rels .... [GAP→T27]                  └── [GAP] case-variant keys (T54)
  ├── streamed size counting ........ [GAP→T19]                [+] Source refresh (DM-5/6)
  └── canonicalisation .............. [GAP→T48]                  ├── [GAP] unreachable share (T14)
[+] dataset_service                                              ├── [GAP] locked file (T15)
  ├── classify new/updated/unchanged  [GAP→T1-T5]                ├── [GAP] truncated file → needs_review (T50)
  ├── owner on date / former staff .. [GAP→T28,T49]              └── [GAP] scheduled run while app commits (T44)
  ├── window-scoped missing ......... [GAP→T8]                 [+] Drill-through
  ├── moved record old+new keys ..... [GAP→T46]                  ├── [GAP] staff 403 (T26)
  ├── held months ................... [GAP→T47]                  └── [GAP] held footer (T47)
  └── derivation / zero-row removal . [GAP→T1,T31]             [+] Error states
[+] submission_service._upsert_perf ... [★★★ TESTED] existing perf tests (write_result path) + T12
[+] guard assert_not_dataset_fed ....... [GAP→T30, T52 structural]
[+] _whole_fy_delete guard ............. [GAP→T30]
[+] legacy routes wrappers ............. [GAP→T32]
[+] tools: probe / import_file / refresh  [GAP→T27, T42]

COVERAGE (proposed code): 1/27 paths with an existing ★★★ test; every GAP has a named proposed test.
QUALITY of proposed tests: all ★★★ targets (behaviour + edge + error).  GAPS: 26 → all mapped (4 browser E2E).
LLM/eval scope: none (no prompt or LLM change).
```

- **Regression rule.** Existing behaviour at risk:
  - `write_result` (extraction);
  - the five legacy import routes;
  - `_whole_fy_delete`;
  - the dashboards.

  The contract to preserve is T22, T32, the existing 87 tests and T12. It was carried forward from the approved CEO block, so no new question.
- **Value cards:** one per critical path and edge case, in the test plan artifact.
- **Tests made obsolete:** none. The existing tests assert behaviour that the wrappers keep.
- **Test plan artifact:** `~/.gstack/projects/nnivog-MPCP/govinda.upadhyay-fix-phase-0-1-eng-review-test-plan-20261115-*.md`.

**Section 4: Performance.**
- [CRITICAL] (confidence: 9/10) Reader blocking during the commit. The scale is the 200k-row budget × the page writes of `ds_records`, `import_batch_rows` and the indexes, against a 2 MB cache → E1. Budget: T36 (≤ 60 s, reader < 1 s).
- [INFORMATIONAL] (confidence: 9/10) `update_cache` `COUNT(*)` per derived key: O(keys × perf rows per FY). Small today (1 perf row, measured), unknown at scale → E21, once per FY.
- [INFORMATIONAL] (confidence: 8/10) Per-row SQL lookups for 200k rows run twice (preview plus the re-check) → preloaded maps (E1, M11).
- [INFORMATIONAL] (confidence: 7/10) sharedStrings memory, bounded by `MPCP_IMPORT_PARSE_SLOTS` → E22.
- [INFORMATIONAL] (confidence: 6/10) Medium confidence, verify: one extra indexed read per write request for the E3 marker. Negligible at today's scale (unknown requests/s).

Dispositions: all accepted. Hot path budget: named (T36).

**Failure modes registry.**

| New path | Realistic failure | Test | Handling | User sees |
|---|---|---|---|---|
| Commit (UI) | dashboards stall during a 200k commit | T36 | E1 | nothing (reads continue) |
| Commit (CLI) | scheduled refresh collides with an admin commit | T44 | E3 marker | clear `import_running` |
| Commit crash | process killed mid-commit | T44, T12 | rollback + stale marker recovery | batch `failed: commit_interrupted` |
| Double click | second commit of the same batch | T45 | E4 | stored result |
| Refresh | truncated export auto-commits and flags everything missing | T50 | E13 | `needs_review` |
| Refresh | type drift xlsx↔CSV duplicates every record | T48 | E9 | nothing (all unchanged) |
| Refresh | record moves to another month or employee | T46 | E7 | updated months |
| Refresh | held month counted ≠ total | T47 | E8 | held footer |
| FY delete | admin clears an FY containing derived rows | T30 | E18 | clear `dataset_fed_cp` |
| Ownership | removal only in `emp_cps` never closes the assignment | T53 | E20 | correct owner-on-date rejects |
| Source path | junction escapes the allowed root | T20 | E24 | `source_outside_roots` |

Critical gaps (no test, no handling, silent): **0** after the C.10 amendments. Before them: 3 (E1, E13, E18).

**NOT in scope (Eng).**
- Switching to WAL: rejected, decision 28.
- Calling the app over HTTP from the CLI tools: rejected, decision 30.
- A `sectors.active` column: rejected, decision 40.
- INCREMENTAL mode: deferred, OD-DM11.
- NAV direct connector, notifications and snapshot datasets: TODOS.md.
- A multi-process web server: not planned; the app lock stays.

**What already exists (reused).**
- `write_result` checks and upsert, reused through `_upsert_perf`/`check_write`;
- `core.immediate`;
- `core.attach` plus `log_audit(conn=)` for an atomic dept+master audit (rollback journal);
- `assignment_service.reconcile`;
- `runner` plus pre-migration backups;
- `backup.create_backup` (pre-delete);
- the `_cli` contract;
- `_import_summary`, `showImportResults` and `confirmDestructive`;
- `calendar_service`;
- the staff TEMP VIEW.

**Worktree parallelization.**

| Step | Modules touched | Depends on |
|---|---|---|
| DM-0 probe + docs | `tools/`, `docs/` | — |
| DM-1a patch | `app.py`, `services/submission_service` | — |
| DM-3 engine + datasets | `services/`, `database/migrations/`, `app.py`, `index.html` | DM-1a, DM-0 |
| DM-4 derivation | `services/`, `app.py`, `index.html` | DM-3 |
| DM-1/DM-2 masters | `services/master_import`, `app.py`, `index.html` | DM-3 |
| DM-5/DM-6 sources | `services/source_service`, `tools/` | DM-3 (DM-4) |

- Lane A: DM-0 (tools/docs). Lane B: DM-1a (`app.py`/services).
- Launch A and B together, merge both, then continue sequentially (DM-3 → DM-4 → DM-1 → DM-2 → DM-5 → DM-6).
- Conflict flag: `app.py` and `index.html` are shared by every later phase, so those phases stay sequential.
- Result: 2 lanes at the start (2 parallel), then sequential.

**Implementation Tasks.** Synthesised from this review's findings. Check each one off as it ships.

Effort ratios assumed: architecture ×5, features ×30, tests ×50.

- [ ] **T1 (P1, human: ~1d / CC: ~1h)**: import_engine. Classify before BEGIN, large import cache, master writes last.
  - Surfaced by: Section 1, E1/E2.
  - Files: `services/import_engine.py`, `database/core.py`.
  - Verify: T36.
- [ ] **T2 (P1, human: ~1d / CC: ~1h)**: import_engine + app. `committing` CAS marker, `before_request` check, stale recovery; the CLI may run alongside the app.
  - Surfaced by: Section 1, E3/E4.
  - Files: `services/import_engine.py`, `app.py`, `tools/import_file.py`, `tools/refresh_source.py`.
  - Verify: T44, T45.
- [ ] **T3 (P1, human: ~2h / CC: ~10min)**: guard. Cover `_whole_fy_delete` and its three routes.
  - Surfaced by: Section 1, `app.py:1279`.
  - Files: `app.py`.
  - Verify: T30.
- [ ] **T4 (P1, human: ~4h / CC: ~20min)**: schema. Add `ds_cp_links`, `import_decisions`, `ds_conflicts`, `ds_held`, `is_current` and the import_batches marker/basis columns.
  - Surfaced by: Section 2, E19.
  - Files: `database/migrations/m0005..m0007`.
  - Verify: T24, T33.
- [ ] **T5 (P1, human: ~1d / CC: ~1h)**: dataset_service. Canonical keys and hashes, re-derive old and new keys, held months, former staff.
  - Surfaced by: Subagent H7-H10.
  - Files: `services/dataset_service.py`.
  - Verify: T46-T49.
- [ ] **T6 (P1, human: ~4h / CC: ~20min)**: refresh safety. One definition of "clean", the drop check, window consistency, ISO dates.
  - Surfaced by: Subagent M1-M3.
  - Files: `services/import_engine.py`, `services/source_service.py`.
  - Verify: T50, T42.
- [ ] **T7 (P2, human: ~2h / CC: ~10min)**: structural perf-writer test.
  - Surfaced by: Section 1, red flag 5.
  - Files: `tests/`.
  - Verify: T52.
- [ ] **T8 (P2, human: ~4h / CC: ~20min)**: ownership. Edit both legacy tables, per-pair overlap check, one primary per CP.
  - Surfaced by: Section 2, `assignment_service.py:22`.
  - Files: `services/master_import.py`, `app.py`.
  - Verify: T53.
- [ ] **T9 (P2, human: ~4h / CC: ~20min)**: readers and sources. defusedxml, streamed size counting, Windows path checks, read scope by kind, CSV prefixes.
  - Surfaced by: Subagent M9, M10, M12, L5.
  - Files: `services/import_readers.py`, `services/source_service.py`, `permission_service.py`.
  - Verify: T18-T21.
- [ ] **T10 (P2, human: ~2h / CC: ~10min)**: DM-1a. Extract `_upsert_perf`/`check_write`, keep `update_cache` once per FY, add `_cli` exit helpers.
  - Surfaced by: Section 2/4, E21/E30.
  - Files: `services/submission_service.py`, `tools/_cli.py`.
  - Verify: existing 87 tests, T12, T42.
- [ ] **T11 (P3, human: ~1h / CC: ~5min)**: owner. Answer OD-DM5, including the derived row's `actual_val`/`target_val`/`unit`, and the OD-DM14 per-dataset lag.
  - Surfaced by: Section 2, `submission_service.py:36/:230`.
  - Files: none.
  - Verify: T34, T35.

**Unresolved decisions that may bite you later:** none in this review. The owner decisions OD-DM5, OD-DM14, OD-DM16 and OD-DM18 remain open, from earlier phases.

**Completion summary.**
- Step 0: Scope Challenge, scope accepted as-is.
- Reality rows: 8/8 applicable rows emitted (`PLAN_REALITY` below); 0 unverified premises.
- Architecture Review: 6 issues found.
- Code Quality Review: 6 issues found.
- Test Review: diagram produced; 26 gaps identified, all mapped to proposed tests (T44-T54 new).
- Performance Review: 5 issues found.
- NOT in scope: written.
- What already exists: written.
- TODOS.md updates: 4 items, auto-written (autoplan).
- Failure modes: 0 critical gaps after amendments (3 before).
- Unresolved decisions: 0 in this review.
- Outside voice: Codex unavailable (not installed); native subagent completed (29 findings).
- Parallelization: 2 lanes; 2 parallel, then sequential.
- Lake Score: N/A (auto-decided; no Completeness-scored answers).

<!-- autoplan-accepted:eng -->
- C.10 is the binding engineering contract. Where other sections differ, C.10 wins.
  - **Locking (E1-E5):**
    - classification and lookups run before `BEGIN IMMEDIATE`;
    - the import connection uses a large cache and `temp_store=MEMORY`; WAL stays off;
    - master.db writes come last before COMMIT;
    - a `committing` marker in the department DB serves the app and the CLI tools alike, with stale-marker recovery;
    - a double commit returns `import_running`, then the stored result;
    - `awaiting_review` is committable.

    Verify: T36, T44, T45, T43.
  - **Correctness on refresh data (E6-E15):**
    - the stale basis and outcome digest;
    - a moved record re-derives its old and new keys, and is rejected if either period is in a locked FY;
    - held reviewed months and Keep-manual keys apply record changes but hold the perf result, are excluded from reconciliation and get their own drill-through footer;
    - canonical JSON-array keys and hashes;
    - former staff and closed CPs are accepted with a warning while owner-on-date still applies;
    - one definition of "clean";
    - ISO dates only;
    - the truncated-file guard;
    - a per-dataset reviewed-month lag (as an OD-DM14 recommendation);
    - `source` flips to manual on hand edits, and a successor dataset adopts only unedited rows.

    Verify: T46-T51, T25, T47.
  - **Structure (E16-E20):**
    - kind adapters under an engine that owns the batch lifecycle;
    - a structural test listing every perf writer;
    - whole-FY deletes guarded (`_whole_fy_delete`);
    - new tables `ds_cp_links`, `import_decisions`, `ds_conflicts`, `ds_held` and `perf_datasets.is_current`;
    - ownership edits touch both `cp_owners` and `emp_cps`; co-owners allowed; one primary per CP.

    Verify: T52, T30, T33, T53.
  - **Performance and security (E21-E26):**
    - `update_cache` once per FY;
    - a grouped derivation query;
    - at most 2 parse slots;
    - `defusedxml` for MPCP's own XML parsing and streamed size counting;
    - Windows junction/ADS/final-path checks;
    - read scope by batch kind;
    - CSV prefixes for `= + - @` tab CR on string cells.

    Verify: T36, T19, T20, T21, T18.
  - **Smaller items (E27-E30):**
    - master undo respects later references;
    - transition-only missing logging;
    - bulk conflict resolution;
    - `_upsert_perf`/`check_write` extracted in DM-1a;
    - `_cli` exit-code helpers 2 and 3.

    Verify: T16, T23, T42, T32.
- Migrations: `m0006` adds `ds_cp_links` and `import_decisions`; `m0007` adds `ds_conflicts` and `ds_held`. The sector and role indexes use `COLLATE NOCASE` after a case-insensitive precheck. Verify: T24, T33, T54.
- **Narrowed or superseded earlier obligations (C.0 / C.10 win; do not build the old forms):**
  - CEO counting bullet and staff-visibility bullet: there are no "unattributed" records or lists after C.0. Records are counted or not counted by Status only.
  - CEO reconciliation bullet: Keep-manual keys and held reviewed months are excluded as well (E8).
  - CEO conflict bullet "A replacing dataset adopts old `dataset:*` rows": only unedited rows are adopted (E15).
  - CEO commit bullet "re-classifies every row": this runs against preloaded maps, and the stale check also compares the E6 basis.
  - DX "Clean" for `import_file`, and D.3 auto-commit: one definition (E11).
- OD-DM5 now states both of today's status rules (`calc_status` at `submission_service.py:36`, the ≥ 95 % additive rule at `:230`). It also asks the owner what derived rows store in `actual_val`, `target_val` and `unit`. No scoring rule changes without the owner. Verify: T34.
<!-- /autoplan-accepted:eng -->
