# MPCP test results

Generated 2026-12-29 17:36 by `tools/make_test_report.py` from `pytest --junitxml`.

**230 passed, 0 failed, 1 skipped.**

Tests build fresh databases through the migration runner and use synthetic data only.

| Module | Test | Result | Seconds |
|---|---|---|---|
| test_dm0_probe | `test_clean_csv_exits_0_and_never_writes` | passed | 5.88 |
| test_dm0_probe | `test_every_reject_reason_is_reported_with_strict_exit_3` | passed | 12.71 |
| test_dm0_probe | `test_owner_check_warn_turns_owner_gaps_into_warnings` | passed | 5.59 |
| test_dm0_probe | `test_xlsx_table_read_by_name_gives_same_keys_as_csv` | passed | 15.18 |
| test_dm0_probe | `test_window_falls_back_to_report_range_table` | passed | 9.63 |
| test_dm0_probe | `test_data_model_only_workbook_is_explained` | passed | 6.63 |
| test_dm0_probe | `test_part_size_limit_is_enforced_while_streaming` | passed | 16.34 |
| test_dm0_probe | `test_renamed_non_zip_is_file_type` | passed | 3.13 |
| test_dm0_probe | `test_missing_column_is_structure_changed_even_without_strict` | passed | 3.88 |
| test_dm0_probe | `test_inconsistent_window_columns` | passed | 1.97 |
| test_dm0_probe | `test_usage_errors_exit_2` | passed | 3.72 |
| test_dm0_probe | `test_inline_definition_without_db` | passed | 1.79 |
| test_dm0_probe | `test_record_rules` | passed | 0.02 |
| test_dm1_masters | `test_employee_upload_preview_commit_and_undo` | passed | 4.78 |
| test_dm1_masters | `test_undo_refused_after_a_later_edit_or_use` | passed | 7.63 |
| test_dm1_masters | `test_sensitive_change_needs_a_tick_and_reason` | passed | 5.21 |
| test_dm1_masters | `test_rules_deleted_keys_duplicates_and_owners` | passed | 7.64 |
| test_dm1_masters | `test_sector_insert_cannot_be_undone` | passed | 5.62 |
| test_dm1_masters | `test_lookups_are_master_admin_only_and_live_in_master_db` | passed | 6.12 |
| test_dm1_masters | `test_permissions_and_template` | passed | 6.37 |
| test_dm1_masters | `test_auto_employee_codes_keep_counting_past_999` | passed | 4.97 |
| test_dm1_masters | `test_a_master_batch_cannot_be_re_previewed` | passed | 5.41 |
| test_dm1a_imports | `test_employee_xlsx_reads_from_row_2_and_skips_template_examples` | passed | 4.70 |
| test_dm1a_imports | `test_employee_blank_keeps_value_and_clear_token_clears` | passed | 4.52 |
| test_dm1a_imports | `test_employee_unknown_manager_rejects_only_that_row` | passed | 6.62 |
| test_dm1a_imports | `test_mp_import_rejects_unknown_owner_and_audits` | passed | 4.49 |
| test_dm1a_imports | `test_mp_import_blank_cells_keep_values_and_unchanged_rows_write_no_version` | passed | 6.22 |
| test_dm1a_imports | `test_cp_import_unknown_mp_ref_never_detaches` | passed | 4.93 |
| test_dm1a_imports | `test_perf_import_is_atomic_per_file` | passed | 5.97 |
| test_dm1a_imports | `test_import_simple_keeps_same_month_rule_and_rejects_bad_rows` | passed | 5.88 |
| test_dm1a_imports | `test_row_cap_applies_to_legacy_imports` | passed | 4.73 |
| test_dm2_relations | `test_add_owner_with_valid_from_and_primary_then_undo` | passed | 7.51 |
| test_dm2_relations | `test_backdating_refuses_overlap_and_later_dates` | passed | 4.64 |
| test_dm2_relations | `test_remove_owner_closes_the_assignment_including_emp_cps` | passed | 6.93 |
| test_dm2_relations | `test_employee_links_and_one_primary_location` | passed | 4.72 |
| test_dm2_relations | `test_primary_owner_action` | passed | 7.29 |
| test_dm2_relations | `test_undo_of_a_removed_primary_link_restores_the_flag` | passed | 4.79 |
| test_dm3_datasets | `test_first_import_reupload_and_reorder` | passed | 6.43 |
| test_dm3_datasets | `test_update_keeps_history_and_new_rows_are_added` | passed | 4.88 |
| test_dm3_datasets | `test_duplicate_keys_block_commit` | passed | 4.65 |
| test_dm3_datasets | `test_rejected_rows_are_skipped_and_downloadable` | passed | 2.89 |
| test_dm3_datasets | `test_missing_is_window_scoped_and_cleared_on_return` | passed | 3.33 |
| test_dm3_datasets | `test_undo_then_reactivation_needs_a_tick` | passed | 4.27 |
| test_dm3_datasets | `test_stale_preview_is_refused` | passed | 3.02 |
| test_dm3_datasets | `test_insert_only_and_one_dataset_per_cp` | passed | 2.15 |
| test_dm3_datasets | `test_committing_marker_blocks_writes_and_recovers` | passed | 2.10 |
| test_dm3_datasets | `test_commit_is_idempotent_and_expired_batches_refuse` | passed | 2.93 |
| test_dm3_datasets | `test_row_drop_needs_an_admin` | passed | 4.92 |
| test_dm3_datasets | `test_permissions` | passed | 5.36 |
| test_dm3_datasets | `test_import_file_cli` | passed | 12.48 |
| test_dm3_datasets | `test_structure_change_is_refused` | passed | 5.72 |
| test_dm3_datasets | `test_owner_check_warn_always_resolves_one_employee` | passed | 4.99 |
| test_dm3_datasets | `test_full_replace_keeps_a_record_whose_file_row_was_rejected` | passed | 2.81 |
| test_dm3_perf | `test_200k_rows_within_budget` | skipped | 0.00 |
| test_dm4_derivation | `test_derived_result_equals_hand_count_with_the_95_rule` | passed | 3.31 |
| test_dm4_derivation | `test_moved_record_rederives_both_keys_and_zero_rows_are_removed` | passed | 3.54 |
| test_dm4_derivation | `test_manual_rows_are_never_overwritten` | passed | 5.75 |
| test_dm4_derivation | `test_guard_blocks_every_manual_write_to_a_dataset_cp` | passed | 6.45 |
| test_dm4_derivation | `test_reviewed_months_wait_for_a_tick` | passed | 5.64 |
| test_dm4_derivation | `test_full_replacement_needs_confirmation_and_backs_up` | passed | 4.93 |
| test_dm4_derivation | `test_drill_through_lists_every_record_and_respects_staff` | passed | 4.42 |
| test_dm4_derivation | `test_ownership_backdating` | passed | 5.75 |
| test_dm4_derivation | `test_every_perf_writer_is_guarded` | passed | 1.05 |
| test_od16_analytics | `test_by_location_and_by_sector_use_the_masters` | passed | 4.63 |
| test_od16_analytics | `test_an_old_fy_reports_what_was_owed_rather_than_nothing` | passed | 4.79 |
| test_phase0 | `test_sec01_factory_password_forces_change` | passed | 8.29 |
| test_phase0 | `test_sec01_fresh_install_creates_no_admin` | passed | 4.50 |
| test_phase0 | `test_change_password_rules_inline` | passed | 4.59 |
| test_phase0 | `test_master_admins_flagged_by_migration` | passed | 4.79 |
| test_phase0 | `test_csrf_required_on_mutations` | passed | 4.11 |
| test_phase0 | `test_logout_is_a_post_with_csrf` | passed | 4.86 |
| test_phase0 | `test_server_rendered_pages_sign_out_with_their_form_token` | passed | 4.72 |
| test_phase0 | `test_find_backup_refuses_a_path_outside_the_backup_dir` | passed | 4.59 |
| test_phase0 | `test_session_cookie_flags` | passed | 6.32 |
| test_phase0 | `test_problem_json_and_no_cors` | passed | 5.94 |
| test_phase0 | `test_generic_500_hides_exception` | passed | 5.01 |
| test_phase0 | `test_sec02_lockout_and_shared_ip` | passed | 7.00 |
| test_phase0 | `test_admin_clear_lock` | passed | 6.67 |
| test_phase0 | `test_db01_new_department_employee_and_entry` | passed | 6.73 |
| test_phase0 | `test_master_admin_without_department_gets_dept_required` | passed | 4.35 |
| test_phase0 | `test_no_positional_inserts` | passed | 0.08 |
| test_phase0 | `test_single_get_master_conn` | passed | 0.00 |
| test_phase0 | `test_user_created_after_migration_0002` | passed | 4.36 |
| test_phase0 | `test_failed_migration_leaves_db_unchanged` | passed | 4.62 |
| test_phase0 | `test_legacy_db_migrates_with_empty_schema_diff` | passed | 0.45 |
| test_phase0 | `test_duplicate_precheck_aborts` | passed | 0.09 |
| test_phase0 | `test_migrate_lock_times_out` | passed | 5.01 |
| test_phase0 | `test_backup_change_restore` | passed | 4.71 |
| test_phase0 | `test_backup_rotation_keeps_pinned` | passed | 4.97 |
| test_phase0 | `test_restore_refused_while_app_running` | passed | 4.69 |
| test_phase0 | `test_restore_failure_on_second_rename_is_all_or_nothing` | passed | 4.60 |
| test_phase0 | `test_staged_restore_rejections_and_failure_folder` | passed | 4.52 |
| test_phase0 | `test_staged_restore_success_via_api` | passed | 4.72 |
| test_phase0 | `test_health_master_only_and_no_secret` | passed | 4.96 |
| test_phase0 | `test_tools_exit_codes` | passed | 14.44 |
| test_phase0 | `test_migrate_dry_run_does_not_touch_originals` | passed | 5.18 |
| test_phase0 | `test_error_codes_documented` | passed | 0.01 |
| test_phase1 | `test_every_route_has_a_policy` | passed | 0.00 |
| test_phase1 | `test_every_accepted_method_has_a_policy` | passed | 0.00 |
| test_phase1 | `test_login_only_routes_are_read_only_or_self_scoped` | passed | 0.00 |
| test_phase1 | `test_index_has_no_bare_fetch` | passed | 0.04 |
| test_phase1 | `test_inline_handler_arguments_survive_quotes_and_angle_brackets` | passed | 0.32 |
| test_phase1 | `test_no_replace_or_ignore_on_perf` | passed | 0.01 |
| test_phase1 | `test_authz_staff_cannot_edit_master_data_or_delete` | passed | 4.71 |
| test_phase1 | `test_authz_perf_delete_paths_need_capability` | passed | 5.53 |
| test_phase1 | `test_authz_escalation_rules` | passed | 4.86 |
| test_phase1 | `test_department_isolation` | passed | 5.47 |
| test_phase1 | `test_staff_read_scope` | passed | 4.50 |
| test_phase1 | `test_reused_emp_code_does_not_widen_scope` | passed | 4.29 |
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
| test_phase1 | `test_cal_out_of_range_rejected` | passed | 4.69 |
| test_phase1 | `test_date_fy_mismatch` | passed | 5.66 |
| test_phase1 | `test_lock_blocks_every_write_path` | passed | 5.93 |
| test_phase1 | `test_whole_fy_delete_rules` | passed | 4.82 |
| test_phase1 | `test_add_mode_accumulates_and_replace_needs_perf_edit` | passed | 6.13 |
| test_phase1 | `test_staff_ownership_and_link` | passed | 4.60 |
| test_phase1 | `test_admin_without_link_can_enter` | passed | 5.39 |
| test_phase1 | `test_closed_and_deleted_cp_reject` | passed | 4.64 |
| test_phase1 | `test_idempotency_replay_and_reuse` | passed | 4.33 |
| test_phase1 | `test_conc01_twelve_concurrent_adds` | passed | 5.25 |
| test_phase1 | `test_parallel_same_idempotency_key_writes_once` | passed | 5.31 |
| test_phase1 | `test_busy_returns_503` | passed | 5.06 |
| test_phase1 | `test_cross_department_contention_returns_busy` | passed | 5.03 |
| test_phase1 | `test_audit_failure_rolls_back_delete` | passed | 4.59 |
| test_phase1 | `test_perf_put_moves_key_and_rejects_collision` | passed | 4.86 |
| test_phase1 | `test_imports_skip_existing_and_simple_reject_for_non_editor` | passed | 5.20 |
| test_phase1 | `test_md01_cp_delete_keeps_history_and_restore` | passed | 4.94 |
| test_phase1 | `test_md04_duplicate_ref_rejected` | passed | 4.56 |
| test_phase1 | `test_restore_is_audited` | passed | 4.68 |
| test_phase1 | `test_md02_md03_creator_publish` | passed | 4.67 |
| test_phase1 | `test_imp03_employee_reimport_keeps_id` | passed | 4.60 |
| test_phase1 | `test_department_delete_deactivates` | passed | 4.32 |
| test_phase1 | `test_layouts_keyed_by_session_user` | passed | 4.74 |
| test_phase1 | `test_hist01_cp_target_change_versioned` | passed | 4.73 |
| test_phase1 | `test_closed_assignment_stops_submission` | passed | 4.78 |
| test_phase1 | `test_transfer_moves_person_and_keeps_history` | passed | 4.27 |
| test_phase1 | `test_transfer_failure_leaves_all_three_dbs_unchanged` | passed | 4.46 |
| test_phase1 | `test_transfer_to_inactive_department_rejected` | passed | 4.70 |
| test_phase1 | `test_health_reports_no_assignment_mismatch` | passed | 4.41 |
| test_phase2 | `test_an_unset_tolerance_never_falls_back_to_the_old_five_percent` | passed | 0.00 |
| test_phase2 | `test_a_zero_tolerance_is_explicit_and_is_not_the_same_as_unset` | passed | 0.00 |
| test_phase2 | `test_tolerance_widens_the_threshold_in_the_direction_that_helps` | passed | 0.00 |
| test_phase2 | `test_a_negative_tolerance_is_a_policy_error_not_a_score` | passed | 0.00 |
| test_phase2 | `test_a_missing_actual_is_never_a_silent_compliant` | passed | 0.00 |
| test_phase2 | `test_direction_comes_from_the_cp_not_from_sniffing_the_unit` | passed | 0.00 |
| test_phase2 | `test_a_cp_whose_target_could_not_be_parsed_is_not_scored` | passed | 0.00 |
| test_phase2 | `test_a_zero_target_is_met_or_missed_never_divided_by` | passed | 0.00 |
| test_phase2 | `test_overachievement_is_recorded_in_full_and_capped_only_for_roll_up` | passed | 0.00 |
| test_phase2 | `test_a_range_cp_is_compliant_inside_its_band_and_scored_against_the_bound_it_missed` | passed | 0.00 |
| test_phase2 | `test_zero_percent_is_red_and_only_a_missing_score_is_grey` | passed | 0.00 |
| test_phase2 | `test_unset_weights_reproduce_todays_equal_treatment_exactly` | passed | 0.00 |
| test_phase2 | `test_weights_must_total_one_hundred_and_are_never_rescaled` | passed | 0.00 |
| test_phase2 | `test_thirds_entered_by_hand_are_accepted` | passed | 0.00 |
| test_phase2 | `test_mixing_set_and_unset_weights_under_one_mp_is_refused` | passed | 0.00 |
| test_phase2 | `test_a_negative_weight_is_refused` | passed | 0.00 |
| test_phase2 | `test_the_roll_up_is_the_weighted_mean_of_the_level_below` | passed | 0.00 |
| test_phase2 | `test_a_high_volume_cp_cannot_decide_the_roll_up_by_itself` | passed | 0.00 |
| test_phase2 | `test_a_missed_month_lowers_submissions_and_leaves_the_score_alone` | passed | 0.00 |
| test_phase2 | `test_not_submitting_anything_scores_nothing_rather_than_one_hundred_percent` | passed | 0.00 |
| test_phase2 | `test_a_row_that_cannot_be_scored_still_counts_as_submitted` | passed | 0.00 |
| test_phase2 | `test_the_migration_seeds_a_direction_and_flags_every_one_for_review` | passed | 3.81 |
| test_phase2 | `test_every_backfilled_cp_starts_with_an_unset_tolerance_and_no_weight` | passed | 4.37 |
| test_phase2 | `test_a_backfilled_cp_cannot_be_scored_until_its_tolerance_is_set` | passed | 4.59 |
| test_phase2 | `test_the_migration_parses_a_target_once_and_reports_what_it_cannot_read` | passed | 4.05 |
| test_phase2 | `test_running_the_migration_again_changes_nothing` | passed | 4.23 |
| test_phase2 | `test_a_cp_created_today_already_carries_its_scoring_rule` | passed | 3.97 |
| test_phase2 | `test_load_joins_each_row_to_the_cp_definition_that_scores_it` | passed | 4.12 |
| test_phase2 | `test_a_row_whose_cp_was_deleted_still_appears_and_is_not_scored` | passed | 4.12 |
| test_phase2 | `test_expected_periods_follow_the_cp_frequency` | passed | 0.00 |
| test_phase2 | `test_a_quarterly_cp_is_satisfied_by_a_result_in_any_month_of_the_quarter` | passed | 4.56 |
| test_phase2 | `test_a_month_with_no_result_becomes_a_missing_row_carrying_its_group_fields` | passed | 4.39 |
| test_phase2 | `test_an_assignment_that_starts_midyear_is_not_missing_before_it_existed` | passed | 4.14 |
| test_phase2 | `test_not_submitting_anything_yields_no_score_rather_than_a_full_one` | passed | 4.22 |
| test_phase2 | `test_the_same_employee_shows_one_figure_whichever_grouping_asks` | passed | 4.05 |
| test_phase2 | `test_record_volume_does_not_move_the_figure` | passed | 4.10 |
| test_phase2 | `test_months_roll_up_as_the_equal_mean_of_their_cells` | passed | 4.05 |
| test_phase2 | `test_grouping_by_cp_needs_no_weights_and_counts_every_row_equally` | passed | 4.04 |
| test_phase2 | `test_a_half_weighted_mp_waits_for_its_weights_instead_of_being_guessed` | passed | 4.06 |
| test_phase2 | `test_period_keys_sort_in_bs_month_order_not_alphabetically` | passed | 4.20 |
| test_phase2 | `test_the_page_holds_no_rag_thresholds_of_its_own` | passed | 0.03 |
| test_phase2 | `test_converted_reports_hold_no_percentage_formula_of_their_own` | passed | 0.01 |
| test_phase2 | `test_one_employee_shows_the_same_figure_on_every_converted_report` | passed | 4.45 |
| test_phase2 | `test_a_report_shows_the_score_and_the_submission_rate_together` | passed | 4.58 |
| test_phase2 | `test_no_volume_or_status_share_formula_survives_in_app_py` | passed | 0.08 |
| test_phase2 | `test_a_staff_report_names_no_colleague_through_their_missing_months` | passed | 4.57 |
| test_phase2 | `test_the_page_holds_no_roll_up_formula_of_its_own` | passed | 0.06 |
| test_phase2 | `test_the_page_asks_only_for_analytics_routes_that_exist` | passed | 0.01 |
| test_phase2 | `test_a_month_filed_in_full_is_not_reported_as_half_submitted` | passed | 4.58 |
| test_phase2 | `test_every_grouping_returns_the_outcome_counts_with_the_figure` | passed | 5.01 |
| test_phase2 | `test_a_profile_shows_the_owner_s_own_figure_for_an_mp_not_the_department_s` | passed | 4.60 |
| test_phase2 | `test_the_mp_master_no_longer_derives_a_percentage_from_its_typed_counts` | passed | 4.55 |
| test_phase2 | `test_every_figure_producing_route_answers_with_the_policy_figures` | passed | 4.91 |
| test_phase2 | `test_a_report_with_no_fy_filter_still_knows_what_was_missing` | passed | 4.66 |
| test_phase2 | `test_a_saved_result_is_scored_by_its_cp_not_by_the_deleted_guess` | passed | 4.71 |
| test_phase2 | `test_an_entry_with_no_actual_is_stored_unscored_rather_than_as_a_zero` | passed | 4.81 |
| test_phase2 | `test_a_cp_with_no_tolerance_records_the_result_and_scores_nothing` | passed | 4.54 |
| test_phase2 | `test_an_accumulated_month_is_judged_by_the_same_rule_as_a_first_entry` | passed | 4.57 |
| test_phase2 | `test_a_cp_cannot_be_created_without_a_tolerance` | passed | 4.57 |
| test_phase2 | `test_a_cp_cannot_be_created_without_a_direction` | passed | 4.55 |
| test_phase2 | `test_a_tolerance_of_zero_is_a_real_answer_and_not_a_blank` | passed | 4.54 |
| test_phase2 | `test_a_range_cp_needs_both_of_its_bounds` | passed | 4.69 |
| test_phase2 | `test_editing_a_title_keeps_the_cp_s_scoring_definition` | passed | 4.52 |
| test_phase2 | `test_weights_that_do_not_total_one_hundred_are_refused_with_the_sum_named` | passed | 4.95 |
| test_phase2 | `test_a_cp_joining_a_weighted_mp_must_say_what_its_share_is` | passed | 4.49 |
| test_phase2 | `test_a_new_cp_from_excel_must_arrive_scoreable` | passed | 4.87 |
| test_phase2 | `test_no_entry_path_keeps_a_status_formula_of_its_own` | passed | 0.02 |
| test_phase2 | `test_the_dry_run_reports_every_change_and_writes_nothing` | passed | 4.90 |
| test_phase2 | `test_apply_refuses_while_a_live_cp_has_no_tolerance` | passed | 5.17 |
| test_phase2 | `test_apply_writes_the_figures_behind_a_pinned_backup` | passed | 5.90 |
| test_phase2 | `test_review_names_every_cp_still_waiting_on_a_decision` | passed | 5.63 |
| test_phase2 | `test_the_provisional_banner_states_what_is_outstanding_and_then_clears` | passed | 5.48 |
| test_phase2 | `test_the_dry_run_names_the_rows_whose_stored_verdict_it_would_replace` | passed | 4.83 |
| test_phase2 | `test_the_banner_does_not_stay_up_for_a_cp_the_rescore_cannot_fix` | passed | 6.05 |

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
