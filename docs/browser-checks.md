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
