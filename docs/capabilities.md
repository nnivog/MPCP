# Roles and capabilities

The server authorises every route from `services/permission_service.py`. The tab editor in the admin
panel (`tab_permissions`) only controls which tabs are visible; it never grants access.

| Stored role | System role | Capabilities |
|---|---|---|
| `master_admin` | master_admin | everything below, plus `fy.lock`, `fy.delete`, `departments.manage`, `masters.manage`, `audit.view`, `system.admin`, `users.manage_all`, `hard.delete`, `employees.transfer` |
| `dept_admin` | dept_admin | `data.read`, `reports.view`, `perf.submit.own`, `perf.submit.any`, `perf.edit`, `perf.delete`, `perf.import`, `mpcp.edit`, `assign.manage`, `fy.manage`, `users.manage` (own department, never master_admins), `history.restore`, `datasets.manage` (dataset definitions, reactivations, record deactivation, undo of dataset imports), `masters.import` (Master Upload and the employee/MP/CP upload routes, OD-DM8) |
| `moderator` | dept_head | `data.read`, `reports.view`, `perf.submit.own`, `perf.submit.any`, `perf.edit`, `perf.import`, `mpcp.edit`, `assign.manage` (no master uploads since DM-1, OD-DM8) |
| `management_viewer` | management_viewer | `data.read`, `reports.view` |
| `user` | staff | `data.read`, `reports.view`, `perf.submit.own` (own CPs only), `perf.review`; sees only their own results (OD6) |

`perf.review` and `perf.approve` open the review routes; **who may review or approve a given result
comes from `employees.manager_id`, not from the role** (`MPCP_WORKFLOW_POLICY.md` 3.2, OD-W1 a): the
owner's manager reviews, a department head approves, and nobody does either to their own result.
Staff hold `perf.review` because a team lead is often a staff user; for someone who manages nobody
the relationship check refuses every result. Only a **non-compliant** result is reviewed at all
(OD-W2 b), and that is read from the current verdict, so it changes when a CP's rule changes.

Business responsibilities (CP owner) come from `cp_assignments`, not from the role. A staff user must be
linked to an employee record (`users.employee_id`) to submit results.

Defaults follow the owner decisions recorded in the plan (OD6, OD9). Changing them is a code change in
`ROLE_CAPS`.

## CSV report columns

`GET /api/perf/export`:
`FY, BS_Month, Quarter, Emp_Code, Emp_Name, MP_Ref, CP_Ref, Metric, Total, Compliant, Non_Compliant,
Pct_Compliant, Pct_NC, Target_Val, Actual_Val, Unit, Status, Notes`.

`DATA_DIR/reports/duplicates-<db>.csv` (migration pre-check): `table, column, value, count, ids`.

`migration_report` table (per department DB): `migration, table_name, row_id, issue, detail, created_at`;
issues: `emp_unresolved`, `cp_unresolved`, `period_invalid`, `month_mismatch`, `entry_date_invalid`.

Import results (`/api/perf/import`, `/api/perf/import_simple`, `/api/employees/import`): `row, key, outcome
(added | replaced | updated | skipped | rejected), reason`; the UI downloads rejected rows as CSV.
