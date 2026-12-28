# Current Codebase Map — MPCP

As of 2026-11-08. Repository `github.com/nnivog/MPCP`, branch `main`, HEAD `70d212a` (2026-06-19).
Fresh inspection result: `app.py`, `index.html` and the three databases are **byte-identical** to the copies audited on 2026-11-07, so every audit finding still applies.

## 1. Working-tree state (read this first)

| Item | State | Risk |
|---|---|---|
| `app.py` | Modified, uncommitted (+472 / −13 lines vs HEAD) | MPCP Creator Excel work exists only on this disk |
| `index.html` | Modified, uncommitted (+637 / −79 lines vs HEAD) | Same |
| `data/admin.db`, `data/scm.db` | Deleted locally, still tracked in git | A careless `git checkout .` restores them; a commit deletes them from HEAD |
| `data/logistics.db`, `master.db`, `salesmarketing.db` | Modified, tracked | Live data is versioned in git |
| `Master working for claude.xlsx` (15 MB) | Untracked | Personal working file in repo folder |

Before any correction work starts, the uncommitted work must be committed to a branch (see Phase 0 plan, step 0.1).

## 2. Files

| Path | Lines / size | Purpose | Tracked |
|---|---|---|---|
| `app.py` | 4,991 lines | Entire backend: config, schema, 103 routes, HTML templates for login/admin/change-password | Yes |
| `index.html` | 6,679 lines | Entire single-page frontend (vanilla JS, Chart.js 4.4.0, Tom Select 2.3.1 from jsDelivr) | Yes |
| `data/master.db` | 72 KB | Users, departments, masters lookup, audit log, tab permissions | Yes |
| `data/logistics.db` | 264 KB | Logistics department data | Yes |
| `data/salesmarketing.db` | 180 KB | Sales & Marketing (empty, stale schema) | Yes |
| `data/secret.key` | — | Flask session signing key | **Yes (should not be)** |
| `Dockerfile` | 14 lines | `python:3.11-slim`, `COPY . .`, port 7860 | Yes |
| `.github/workflows/sync_hf.yml` | — | Push to HuggingFace on `main`; calls `sync_to_hf.py` which **does not exist** | Yes |
| `requirements.txt` | 3 lines | flask, openpyxl, werkzeug (unpinned) | Yes |
| `MPCP_System_Manual*.md` | 2 files | Manual v2 and v3 (v3 documents business rules) | Yes |
| `BACKUP/` | 4 files | Old copies of app.py / index.html | Yes |
| `files.zip` | 245 KB | Older app.py / index.html snapshots and diffs | Yes |
| `HOD PHOTO.jpg`, `MPCP_EMP000513_Govinda_Upadhyay_*.xlsx`, `Team_MPCP_Book_*.xlsx` | — | Personal / employee data | **Yes (privacy)** |
| `Sample_*.xlsx`, `Sample_Performance.csv`, templates | — | Sample and template files served by `/api/samples/<fname>` | Yes |
| `✕` | 0 bytes | Stray empty file | Yes |

No `.gitignore`, `.dockerignore`, `tests/`, `CLAUDE.md` or `TODOS.md` exist.

## 3. Backend architecture (`app.py`)

```
request ─► before_request auth_guard() (line 238: session check only, no roles)
        ─► route handler (103 routes, no blueprints)
              ├─ get_db() (line 298) ─► data/{dept}.db   (master_admin: ?dept= or active_dept)
              ├─ get_master_conn() ─► data/master.db
              └─ log_audit() (line 67) ─► master.db.audit_log (errors swallowed)
```

| Line range | Area |
|---|---|
| 1–55 | Config. Two competing data-dir variables: `_DATA_DIR` (`/data` or `.`) used only for a boot seed copy; `DATA_DIR` (`MPCP_DATA_DIR` or `./data`) used for everything else. Secret key read from / written to `./data/secret.key` |
| 67–232 | `log_audit`, password hashing (PBKDF2-SHA256, 260k), `init_master_db()` incl. default `admin` creation |
| 238–330 | Auth guard, error handlers (500 returns `str(e)`), BS calendar constants, `FY_MAP` (2079-80 … 2083-84), `ad_date_to_fy_and_month`, `get_db`, `calc_status` |
| 330–500 | `SCHEMA` and `init_db()` with all migrations — **`init_db()` is never called** |
| 503–665 | `_seed()` sample data (only on empty employees table via `init_db`, so effectively dead) |
| 667–1110 | Employees, MPs, CPs CRUD and Excel import/templates |
| 1111–1300 | Roles, cascade links, FY cache / lock |
| 1298–1475 | Performance: generic POST, Quick Entry |
| 1489–2306 | MPCP Creator: publish, set_status, HOD cascade, rollup, lookup, Excel export / upload parser |
| 2307–2620 | Perf templates, export, CSV import, PUT/DELETE, analytics summary |
| 2640–3105 | Cascade tree, sectors, locations, bulk deletes, simple import |
| 3105–3400 | Org tree, org move/assign, analytics widgets, trend, location, sector, dashboard layouts, YoY |
| 3405–3720 | Excel / HTML exports |
| 3720–4000 | Change-password, login pages, auth/me, switch dept, `require_role` (line 3935), `perf_emp_filter` (unused), `_init_dept_db` |
| 3965–4175 | Departments, users, master summary, masters API |
| 4177–4773 | `ADMIN_HTML` template |
| 4774–4990 | Admin panel form routes, audit log, tab permissions |
| 4991 | `app.run(host 0.0.0.0, port 7860)` (Flask dev server in production) |

Routes with a server-side role check: 17 handlers (departments, users, masters write, master summary, audit log, admin panel, tab-permission save, switch dept). All 86 others need only a session.

## 4. Data model

`master.db`: `departments`, `users`, `masters`, `audit_log`, `tab_permissions`.

`{dept}.db` (per department, separate file):

```
employees ─┬─< mp_owners >── mps ──< cps ──< cp_owners >─┬─ employees
           ├─< emp_mps  >── mps        (cps.mp_id → mps.id, no FK)
           ├─< emp_cps  >── cps
           ├─< emp_roles >── roles ──< role_mps / role_cps
           ├─< emp_sectors >── sectors
           ├─< emp_locations >── locations  (+ location_employees duplicate)
           └─ manager_id → employees.id
perf  (fy, bs_month, emp_id, emp_code, mp_ref TEXT, cp_ref TEXT, counts, status)  ← keyed by ref text, no FK
perf_cache (fy, locked)   cascade_links   dashboard_layouts
```

No foreign keys, no unique constraint on `mps.ref`, `cps.ref` or on a performance period. Two ownership tables (`cp_owners`, `emp_cps`) disagree in live data.

Live record counts (read-only copy): Logistics 38 employees, 2 MPs, 5 CPs, **0 perf**; Sales & Marketing all empty; master: 1 department row, 2 users (both master_admin), 123 audit rows.

## 5. Frontend (`index.html`)

Single page; global state `S` loaded by `loadAll()` (line 808); `renderCurrent()` dispatches tabs. Main renderers: Dashboard (6041), Team (1280), Org chart (1343), Master (1510), MPs (1526), CPs (1792), Roles (1890), Data/Bulk delete (2029), Quick Entry (2589/2605), FY cache (3172), Reports (3254–3672), Departments (3807), Users (3965), Locations (4095), Org tree (4595), MPCP Creator (5317), Dashboard builder (6339).

Two separate Quick Entry save paths with different payloads: `qeInlineSave` (2810, omits `actual_val`) and `qeSave` (3074). `qeUpdateFY` is defined twice (3002, 3043). RAG thresholds 95/80 hard-coded in 20+ places. `esc()` (867) used about 300 times for escaping.

## 6. Deployment

GitHub `main` → Action `sync_hf.yml` → HuggingFace Space (Docker). The action references a missing script, so the current sync path cannot be confirmed working. HF Space settings (persistent storage, `MPCP_DATA_DIR`, `SECRET_KEY`) and repo visibility were not verifiable from this machine.
