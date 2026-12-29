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

## Screen checks (Phase 2, 2026-12-29)

Phase 2 rewrote every figure-producing screen, and `index.html` is one 7,000-line script with no
test of its own. These were checked with the repo's own harness rather than a browser:

```bash
python tools/render_fixture.py && node tools/render_check.mjs
```

It loads the page's script in a minimal DOM and renders all 13 screens from the real
`/api/...` payloads, failing on any `undefined%`, `NaN` or `[object Object]`, then prints the
percentages each screen shows so one entity can be compared across them.

| Check | Result |
|---|---|
| All 13 screens render without throwing | pass |
| No screen renders `undefined%`, `NaN` or `[object Object]` | pass |
| FY 2083-84 reads 92.53 % on the dashboard, overview, YoY, MP/CP report, MPs list, Perf Data and Cache Manager | pass |
| Employee A-002 reads 98.8 % on the employee report, Sectors, Locations, the cascade tree and their profile | pass |
| Every figure is shown with its submission rate beside it (4/36, 3/24, 1/12) | pass |

Not checked: real layout and styling; Chart.js itself (the harness stubs it, so chart
*rendering* is unverified even though the data passed to each chart is); and the DOM insertion
of the provisional-scores banner (its logic moved to the server in 2d and is tested there, but
the stub DOM is too permissive to prove the element appears). A browser pass over the
Phase 2 screens is still worth doing before the pilot.
