# MPCP test results

Generated 2026-11-11 10:49 by `tools/make_test_report.py` from `pytest --junitxml`.

**87 passed, 0 failed, 0 skipped.**

Tests build fresh databases through the migration runner and use synthetic data only.

| Module | Test | Result | Seconds |
|---|---|---|---|
| test_phase0 | `test_sec01_factory_password_forces_change` | passed | 2.87 |
| test_phase0 | `test_sec01_fresh_install_creates_no_admin` | passed | 1.73 |
| test_phase0 | `test_change_password_rules_inline` | passed | 1.86 |
| test_phase0 | `test_master_admins_flagged_by_migration` | passed | 1.73 |
| test_phase0 | `test_csrf_required_on_mutations` | passed | 1.72 |
| test_phase0 | `test_session_cookie_flags` | passed | 1.78 |
| test_phase0 | `test_problem_json_and_no_cors` | passed | 1.75 |
| test_phase0 | `test_generic_500_hides_exception` | passed | 1.77 |
| test_phase0 | `test_sec02_lockout_and_shared_ip` | passed | 2.69 |
| test_phase0 | `test_admin_clear_lock` | passed | 2.66 |
| test_phase0 | `test_db01_new_department_employee_and_entry` | passed | 2.03 |
| test_phase0 | `test_master_admin_without_department_gets_dept_required` | passed | 1.77 |
| test_phase0 | `test_no_positional_inserts` | passed | 0.01 |
| test_phase0 | `test_single_get_master_conn` | passed | 0.00 |
| test_phase0 | `test_user_created_after_migration_0002` | passed | 1.91 |
| test_phase0 | `test_failed_migration_leaves_db_unchanged` | passed | 1.64 |
| test_phase0 | `test_legacy_db_migrates_with_empty_schema_diff` | passed | 0.21 |
| test_phase0 | `test_duplicate_precheck_aborts` | passed | 0.05 |
| test_phase0 | `test_migrate_lock_times_out` | passed | 2.31 |
| test_phase0 | `test_backup_change_restore` | passed | 2.03 |
| test_phase0 | `test_backup_rotation_keeps_pinned` | passed | 2.25 |
| test_phase0 | `test_restore_refused_while_app_running` | passed | 2.04 |
| test_phase0 | `test_restore_failure_on_second_rename_is_all_or_nothing` | passed | 2.02 |
| test_phase0 | `test_staged_restore_rejections_and_failure_folder` | passed | 2.03 |
| test_phase0 | `test_staged_restore_success_via_api` | passed | 2.09 |
| test_phase0 | `test_health_master_only_and_no_secret` | passed | 2.03 |
| test_phase0 | `test_tools_exit_codes` | passed | 7.16 |
| test_phase0 | `test_migrate_dry_run_does_not_touch_originals` | passed | 3.14 |
| test_phase0 | `test_error_codes_documented` | passed | 0.00 |
| test_phase1 | `test_every_route_has_a_policy` | passed | 0.00 |
| test_phase1 | `test_login_only_routes_are_read_only_or_self_scoped` | passed | 0.00 |
| test_phase1 | `test_index_has_no_bare_fetch` | passed | 0.01 |
| test_phase1 | `test_no_replace_or_ignore_on_perf` | passed | 0.01 |
| test_phase1 | `test_authz_staff_cannot_edit_master_data_or_delete` | passed | 1.81 |
| test_phase1 | `test_authz_perf_delete_paths_need_capability` | passed | 2.11 |
| test_phase1 | `test_authz_escalation_rules` | passed | 1.97 |
| test_phase1 | `test_department_isolation` | passed | 2.23 |
| test_phase1 | `test_staff_read_scope` | passed | 2.10 |
| test_phase1 | `test_reused_emp_code_does_not_widen_scope` | passed | 2.13 |
| test_phase1 | `test_cal_month_boundaries[2081-82]` | passed | 0.00 |
| test_phase1 | `test_cal_month_boundaries[2082-83]` | passed | 0.00 |
| test_phase1 | `test_cal_month_boundaries[2083-84]` | passed | 0.00 |
| test_phase1 | `test_cal_july_fy_change[2024-07-14]` | passed | 0.00 |
| test_phase1 | `test_cal_july_fy_change[2024-07-15]` | passed | 0.00 |
| test_phase1 | `test_cal_july_fy_change[2024-07-16]` | passed | 0.00 |
| test_phase1 | `test_cal_july_fy_change[2024-07-17]` | passed | 0.00 |
| test_phase1 | `test_cal_july_fy_change[2025-07-14]` | passed | 0.00 |
| test_phase1 | `test_cal_july_fy_change[2025-07-15]` | passed | 0.00 |
| test_phase1 | `test_cal_july_fy_change[2025-07-16]` | passed | 0.00 |
| test_phase1 | `test_cal_july_fy_change[2025-07-17]` | passed | 0.00 |
| test_phase1 | `test_cal_july_fy_change[2026-07-14]` | passed | 0.00 |
| test_phase1 | `test_cal_july_fy_change[2026-07-15]` | passed | 0.00 |
| test_phase1 | `test_cal_july_fy_change[2026-07-16]` | passed | 0.00 |
| test_phase1 | `test_cal_july_fy_change[2026-07-17]` | passed | 0.00 |
| test_phase1 | `test_cal_july_fy_change[2027-07-14]` | passed | 0.00 |
| test_phase1 | `test_cal_july_fy_change[2027-07-15]` | passed | 0.00 |
| test_phase1 | `test_cal_july_fy_change[2027-07-16]` | passed | 0.00 |
| test_phase1 | `test_cal_july_fy_change[2027-07-17]` | passed | 0.00 |
| test_phase1 | `test_cal_out_of_range_rejected` | passed | 1.96 |
| test_phase1 | `test_date_fy_mismatch` | passed | 1.79 |
| test_phase1 | `test_lock_blocks_every_write_path` | passed | 2.39 |
| test_phase1 | `test_whole_fy_delete_rules` | passed | 1.98 |
| test_phase1 | `test_add_mode_accumulates_and_replace_needs_perf_edit` | passed | 2.13 |
| test_phase1 | `test_staff_ownership_and_link` | passed | 2.01 |
| test_phase1 | `test_admin_without_link_can_enter` | passed | 1.80 |
| test_phase1 | `test_closed_and_deleted_cp_reject` | passed | 2.00 |
| test_phase1 | `test_idempotency_replay_and_reuse` | passed | 1.87 |
| test_phase1 | `test_conc01_twelve_concurrent_adds` | passed | 2.42 |
| test_phase1 | `test_parallel_same_idempotency_key_writes_once` | passed | 2.38 |
| test_phase1 | `test_busy_returns_503` | passed | 2.20 |
| test_phase1 | `test_cross_department_contention_returns_busy` | passed | 2.38 |
| test_phase1 | `test_audit_failure_rolls_back_delete` | passed | 1.87 |
| test_phase1 | `test_perf_put_moves_key_and_rejects_collision` | passed | 2.02 |
| test_phase1 | `test_imports_skip_existing_and_simple_reject_for_non_editor` | passed | 2.19 |
| test_phase1 | `test_md01_cp_delete_keeps_history_and_restore` | passed | 2.06 |
| test_phase1 | `test_md04_duplicate_ref_rejected` | passed | 1.74 |
| test_phase1 | `test_restore_is_audited` | passed | 1.85 |
| test_phase1 | `test_md02_md03_creator_publish` | passed | 1.87 |
| test_phase1 | `test_imp03_employee_reimport_keeps_id` | passed | 1.85 |
| test_phase1 | `test_department_delete_deactivates` | passed | 1.83 |
| test_phase1 | `test_layouts_keyed_by_session_user` | passed | 1.96 |
| test_phase1 | `test_hist01_cp_target_change_versioned` | passed | 1.87 |
| test_phase1 | `test_closed_assignment_stops_submission` | passed | 2.13 |
| test_phase1 | `test_transfer_moves_person_and_keeps_history` | passed | 1.99 |
| test_phase1 | `test_transfer_failure_leaves_all_three_dbs_unchanged` | passed | 1.89 |
| test_phase1 | `test_transfer_to_inactive_department_rejected` | passed | 1.85 |
| test_phase1 | `test_health_reports_no_assignment_mismatch` | passed | 1.94 |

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
