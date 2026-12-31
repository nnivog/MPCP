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

`GET /api/workflow/queue` and `POST /api/workflow/<id>/<action>` are opened by `perf.submit.own`,
the weakest of the five transitions' capabilities. Which capability a given transition needs is
`workflow_service.TRANSITIONS` — `perf.submit.own` to submit, `perf.review` to take or reject,
`perf.approve` to approve, `perf.edit` to amend — and `assert_can` enforces it there together with
the relationship. The route table holds one entry per route, so stating the per-action rule in both
places would mean maintaining it twice.

`GET /api/workflow/queue` also carries a **department** block — the FY's non-compliant results
that nobody has signed off, and the age of the oldest — but only to someone holding
`perf.approve`, and `null` to everyone else. It is the head's dashboard figure: a failure nobody
picked up sits in its team lead's queue and in no one else's, and under OD-W3 (b) an approval
moves no figure, so the backlog's size and age are the only signal that the review is happening.

`GET /api/workflow/calendar` is scoped like any other report (a staff user sees their own
buckets), and `PUT /api/workflow/window` needs `fy.manage` — the department's submission window
is a period rule, so whoever manages its periods sets it. Changing it rewrites no result:
whether something was late is derived from the window every time it is asked (OD-W5 a).

`GET /api/audit_log` needs `audit.view`, which only a **master_admin** holds. It filters by
action or entity prefix, target, department, actor, free text and a date range, and pages by id
rather than by offset so a row arriving mid-read cannot be shown twice. Whether a department head
should read their own department's trail is a real question, raised in TODOS.md rather than
answered by widening the capability.

Evidence (`/api/perf/<id>/evidence`, `/api/evidence/<id>`) needs `perf.submit.own` to attach or
remove and `reports.view` to read, and the route then checks it is **your own** result unless you
hold `perf.edit` or `perf.submit.any`: attaching a file to someone else's result is putting words
in their mouth. Reading is scoped by the result itself, so a staff user cannot see a colleague's
attachment because they cannot see the colleague's result (OD6). Files are always served as an
attachment with `X-Content-Type-Options: nosniff`.

**The one widening of OD6's staff read scope.** A reviewer's queue reads the results of the
employees `workflow_service.reviewed_by` names, which for a staff team lead means rows the staff
view would otherwise hide: nobody can review what they cannot see. It is the queue and nothing
else — a lead's reports do not appear in their reports, exports or dashboards. `MPCP_WORKFLOW_POLICY.md`
3.9 (OD-W8) puts the broader question to the owner.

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
