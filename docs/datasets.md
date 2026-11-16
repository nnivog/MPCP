# Performance datasets

A dataset is one report (for example the STPL Good Dispatch Register) that MPCP imports row by row. Each row is
one document line measured against one Checking Point. MPCP keeps every record once, updates it when a later
file changes it, and never deletes it. (Turning records into monthly results arrives with DM-4.)

## 1. The standard columns

Every report delivers the same columns, built in Power Query (see `docs/powerquery/Report_STPL_GDR.m`):

| Column | Required | Meaning |
|---|---|---|
| `Company` | yes | STPL or SAP |
| `Doc_No` | yes | document number |
| `Doc_Line` | when the key includes it | line number or second identifier |
| `CP_Ref` | yes | the Checking Point this row measures |
| `Emp_Code` | yes | the employee accountable; must own `CP_Ref` on `Event_Date` in MPCP |
| `Event_Date` | yes | ISO `YYYY-MM-DD` or an Excel date; sets the month and FY |
| `Branch_Code` | yes | a code from Locations |
| `Sector_Code` | yes | a code from Sectors |
| `Status` | yes | `C`, `NC`, `PENDING` or `EXCLUDED` |
| `Raw_Status`, `FY`, `Window_From`, `Window_To` | optional | label, cross-check, coverage window |

Any other column is dropped unless the dataset lists it under "extra columns to keep".
The record key is `Company + Doc_No (+ Doc_Line) + CP_Ref`; re-sorting or re-uploading a file never changes it.

## 2. Dataset Setup (dataset admin)

Data Manager > Dataset Setup > New dataset: code, name, allowed companies, the document key, the CPs it feeds,
where the coverage window comes from, extra columns to keep, and what happens when `Emp_Code` did not own the CP
on the date (reject, the default, or accept with a warning). A CP can be fed by only one active dataset.
The key cannot change after the first version; a new key needs a new dataset code.

## 3. Check the file first

```
python tools/probe_dataset.py <file> --table MPCP_STPL_GDR --definition docs/datasets/stpl_gdr.json --dept logistics --strict
```

The probe reads the database read-only and lists every value MPCP would reject, with its fix. Exit 0 means clean.

## 4. Import

Data Manager > Performance Datasets: choose the dataset and the mode, choose the file, Preview.

- **UPSERT** (default): new keys are added, changed rows updated (the old version is kept), same rows untouched.
- **INSERT ONLY**: existing keys are reported as `rejected: exists`.

The preview shows what blocks the commit, the decisions needed, the counts and every row that is not unchanged.
Rejected rows are skipped and can be downloaded as CSV for the report owner. Records inside the coverage window
that are not in the file are flagged "Missing from source"; they stay active and counted until a dataset admin
deactivates them with a reason. A record that was deactivated returns only when a dataset admin ticks it.
A file with more than `MPCP_DROP_REVIEW_PCT` (20 %) fewer rows than the last import of the same window waits
for a dataset admin to accept the drop. A dept_head who cannot take a decision uses **Send for review**.

While a commit runs, other changes in that department get "Import running" and can be retried after 30 s.
A preview expires after 24 h (`MPCP_PREVIEW_TTL_HOURS`). Committing the same batch twice returns the first result.

From a command line, with the same engine (it may run while the app is running):

```
python tools/import_file.py <file> --dataset STPL_GDR --dept logistics --commit-if-clean --yes --json
```

Exit 0 ok, 3 needs review (nothing committed), 1 failed, 2 usage.

## 5. Undo

Import History > Undo (dataset admin, with a reason). Records the batch created are deactivated, updated records
get their previous version back and missing flags are reversed. Undo is refused when a later import or edit
changed the same records; undo the later batch first.

## Limits

`MPCP_IMPORT_MAX_ROWS` (200000), `MPCP_IMPORT_MAX_MB` (20, parts read), `MPCP_IMPORT_PART_MAX_MB` (100),
`MPCP_IMPORT_MAX_RATIO` (100), `MPCP_PREVIEW_TTL_HOURS` (24), `MPCP_REVIEW_PAUSE_DAYS` (7),
`MPCP_COMMIT_STALE_MINUTES` (15), `MPCP_DROP_REVIEW_PCT` (20), `MPCP_IMPORT_CACHE_MB` (256),
`MPCP_IMPORT_PARSE_SLOTS` (2).

Only the mapped columns of each upload are kept (`data/imports/<batch>/source.mapped.csv`, removed when a preview
expires); the original file is deleted after it is read.
