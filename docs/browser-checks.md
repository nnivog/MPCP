## Browser checks (local, 2026-11-11)

Run with gstack's headless browser against `python app.py` on synthetic demo data (port 7863).
Screenshots: `.gstack/browse-reports/2026-11-11-1037/screenshots/` (not committed).

| Check | Result |
|---|---|
| Sign-in with a flagged account goes to the forced password change page, with the security-update notice and the rules inline | pass |
| Invalid new password shows the reasons next to the fields (too short, mismatch) | pass |
| After the change: dashboard, one-time "Security update" release note, provisional-scores banner, department badge | pass (release note initially missing: fixed by deferring the first `loadAll()`) |
| Quick Entry as staff: only own CPs, "Current total N. This entry adds M, giving N+M", second entry accumulates (10 + 10 = 20) | pass |
| Staff has no "Correct total (replace)"; dept_admin has it, with old → new and a required reason (20 → 18 recorded) | pass |
| Locked FY: lock reason shown before typing, inputs read-only, buttons disabled; server returns `fy_locked` | pass (banner contrast and disabled styling fixed during the check) |
| Delete a CP with results: hidden from lists, report row tagged "Deleted <date>", Restore from "Deleted items" | pass |
| Import with mixed outcomes: summary bar, per-row table with reasons, rejected-rows CSV | pass |

Not checked in a browser: the HuggingFace iframe login (deferred with OD3) and the transfer dialog
(covered by API tests only).

## Browser checks (Phase 2 and 3, 2026-12-30)

Phase 2 rewrote every figure-producing screen and Phase 3 added two more, and `index.html` is one
7,000-line script. Two checks cover it, both in the repo and both runnable by anyone:

```bash
python tools/browser_check.py            # a real headless Chromium against the running app
python tools/browser_check.py --user staffa      # the same, as a staff user
python tools/render_fixture.py && node tools/render_check.mjs   # the stub-DOM harness
```

`browser_check.py` starts the app on a throwaway data directory, signs in, clicks through every
screen, and fails on a JavaScript error, a failed request, a figure rendered as
`undefined`/`NaN`/`[object Object]`, or **a chart canvas that drew nothing**. It writes a
screenshot per screen, and one named `<screen>-FAILED.png` or `signin-stuck.png` when something
will not open — the message on its own rarely says why. `--user NAME` picks the demo user: the
default `heada` is a department admin, `admin_demo` is a master_admin and additionally sees the
audit log, and any other user visits only the screens they may open, which is how a **staff**
view gets looked at.

**What the accessibility check covers, and what it does not.** It settles the parts that are
standards rather than taste: a control a screen reader cannot name, a target too small to hit, a
dialog that traps or loses the keyboard, and whether errors are announced at all. It says nothing
about whether a screen *looks* right, which is still the open design pass. It audits the panel on
screen — or the **dialog**, when one is open, which is where every destructive confirmation and
every form lives.

Two of its first findings were **false positives worth knowing about**: Tom Select keeps the
original `<select>` in the page, hidden from the accessibility tree and out of the tab order, and
labels its own control instead. That one is the user's; the hidden one is an implementation
detail, and the check now skips it.

**Two defects this found while the master-admin view was being added.** The department picker
could reappear over a dashboard the person had already reached, because the list of departments
is fetched *before* the overlay is built and two calls could race. And the harness itself left
the app's stdout pipe undrained: Werkzeug logs a line per request, the pipe fills at 64 KB on
Windows, and the server then blocks on write and stops answering part-way through a run — which
had been showing up as screens that would not open.

| Check | Result |
|---|---|
| All 13 screens open and render (14 as a master_admin, who also has the audit log) | pass |
| No JavaScript error and no failed request on any screen | pass |
| No screen renders `undefined%`, `NaN` or `[object Object]` | pass |
| Every visible chart canvas actually painted | pass |
| FY 2083-84 reads **92.53 %** on the dashboard, Reports Overview, YoY, MP/CP drill-down, Data Manager and the MPs list | pass |
| Employee A-002 reads **98.8 %** on the employee report and By Location; A-003 reads **80 %** on both | pass |
| A-CP-1 reads **92 %** and A-CP-2 **100 %** on the MP/CP drill-down | pass |
| Every figure is shown with its submission rate beside it (4/36 submitted, 11.11 %) | pass |
| The provisional banner names what is outstanding and says how to clear it | pass |
| Quick Entry shows the Actual value field and the CP's scoring rule | pass |
| The CP list shows each CP's rule ("target 95 %, higher is better, tolerance ±5 %") and weight | pass |
| The Review queue lists A-003's failure (76 against a 95 target) with its verdict, its stage and the one action the server allows | pass |
| The dashboard's "Your work" band shows the head 1 failure waiting on them, 50 days old, and 1 of 1 open in the department | pass |
| As **staff** (`--user staffa`, 5 screens): the band shows 21 never filed out of 24 expected, nothing sent back, and **no** department card | pass |
| As **staff**: the Review tab opens and says they review nobody, rather than showing an empty queue | pass |
| "What is owed" lists every expected bucket against its window: as admin 11 overdue, 21 not yet due, 4 filed-undated of 36; as staff 7, 14 and 3 of their own 24 | pass |
| The submission window is shown in words and is editable only with `fy.manage` (no Window button as staff) | pass |
| A queue row carries a paperclip with the count of what is attached to that result | pass |
| Every control on every screen has an accessible name, and no target is under 24×24 CSS pixels (WCAG 2.2 AA 2.5.8) | pass |
| A dialog is `role="dialog"`, focus lands inside it, and **Escape** closes it | pass |
| The region errors and confirmations arrive in is announced (`aria-live`) | pass |
| As **master_admin** (`--user admin_demo`, 14 screens): the department picker is answered once and does not come back, and the audit log lists the sign-in that opened the session | pass |

**Two defects this found that no unit test did:** the exception panel counted months nobody had
filed as "repeat failures" for a CP, and the CP upload banner still listed the old required
columns. Both fixed.

The stub-DOM harness (`render_check.mjs`) is kept because it runs in a second without a browser
and is what to reach for while editing a screen; it renders 15 screens, stubs Chart.js, and
cannot see a chart that fails to draw.

Not checked: visual design and layout (nothing asserts that a screen *looks* right), responsive
and print styles, and the master-admin view. The staff view is now covered for the five screens
a staff user can open; the rest of their experience, and a design pass over the Phase 2 screens,
are still worth doing before the pilot.
