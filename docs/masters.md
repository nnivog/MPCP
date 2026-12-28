# Master upload

Data Manager > Master Upload (dept_admin: employees, locations, sectors, role templates, MPs, CPs;
master_admin also departments and lookup lists). Download the template (sheet `Data`, headers in row 1,
data from row 2; `Instructions`; `Example`), fill it, upload, check the preview, confirm.

| Type | Key | Columns |
|---|---|---|
| Employees | `Emp_Code` | Name, Role, Level (emp_level list), Department, Manager_Code, Email |
| Locations | `Code` | Name, Type (location_type list), Address, Active (Y/N) |
| Sectors | `Code` | Name, Description, Color, Sort_Order |
| Role templates | `Code` | Name, Description, Color, Status (active/inactive) |
| MPs | `Ref` | Title, Target, Frequency, KPI_Total, KPI_C, KPI_NC, Status, Owner_Codes |
| CPs | `Ref` | Title, Target, Frequency, Source, MP_Ref, Status, Owner_Codes |
| Departments | `Code` | Name, Active |
| Lookups | `Category` + `Value` | Label, Sort_Order, Active |
| CP / MP ownership | `Item_Type` + `Item_Ref` + `Emp_Code` | Action (add/remove), Valid_From, Primary (Y/N) |
| Employee links | `Emp_Code` + `Link_Type` + `Code` | Action (add/remove), Primary (Y/N, locations and sectors) |

Rules:

- Keys are compared without regard to case or spaces. A new key adds an item; an existing key updates it.
- **A blank cell keeps the stored value.** Type `#CLEAR` to clear an optional field.
- Unknown references (manager code, MP_Ref, owner code, list value) reject that row with the reason.
- A key that matches only a deleted item is rejected ("deleted, restore first"); uploads never revive it.
- A key twice in one file rejects both rows; the rest of the file still imports.
- Owner_Codes adds owners by default; choose "Replace owners" to make the column the full list.
- Changes to an item that already has results (a CP's target or MP, an MP's target, deactivation, an employee's
  manager) need a tick and a reason in the preview; the reason goes into the version history.
- Only changed items get a new version; unchanged rows write nothing. Nothing is ever deleted.

Undo (Import History): items the batch added are deactivated (employees, MPs and CPs marked deleted; locations,
lookups and departments set inactive; role templates set inactive); changed fields get their old values back with
a new version. Undo is refused when an item was edited later or an added item is now in use (results or
assignments). A batch that added sectors cannot be undone (sectors have no inactive flag).

Ownership rows add or remove one owner; they write the same owner lists the UI uses, and the dated
assignments follow in the same transaction (a removed owner is closed as of yesterday, never deleted).
`Valid_From` back-dates an ownership so older history passes the owner-on-date check: only earlier than the
current start, and never overlapping another period the same employee held for that item (co-owners are fine).
`Primary` names the one primary owner of an item (also: `POST /api/cps/<id>/primary_owner`, `assign.manage`).
Employee links add or remove a location, sector or role; `Primary` keeps one primary location and one primary
sector per employee. Undo reverses the owner lists and links; an owner added by the batch leaves no history.

The old upload buttons (`/api/employees/import`, `/api/mps/import_excel`, `/api/cps/import_excel`) use the same
engine: same answer shape as before, owners replaced as before, and sensitive changes refused with a pointer here.
