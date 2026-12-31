# MPCP test results

Generated 2026-12-31 13:08 by `tools/make_test_report.py` from `pytest --junitxml`.

**297 passed, 0 failed, 1 skipped.**

Tests build fresh databases through the migration runner and use synthetic data only.

| Module | Test | Result | Seconds |
|---|---|---|---|
| test_audit_log | `test_reading_the_trail_needs_audit_view` | passed | 4.14 |
| test_audit_log | `test_the_lifecycle_of_one_result_can_be_read_back` | passed | 5.22 |
| test_audit_log | `test_free_text_and_the_other_filters_narrow_the_same_trail` | passed | 5.88 |
| test_audit_log | `test_an_attachment_is_in_the_trail_with_what_it_was` | passed | 4.81 |
| test_audit_log | `test_paging_is_by_id_so_a_row_arriving_mid_read_cannot_repeat_one` | passed | 4.90 |
| test_audit_log | `test_a_date_range_covers_the_whole_of_its_last_day` | passed | 4.45 |
| test_dm0_probe | `test_clean_csv_exits_0_and_never_writes` | passed | 5.74 |
| test_dm0_probe | `test_every_reject_reason_is_reported_with_strict_exit_3` | passed | 9.48 |
| test_dm0_probe | `test_owner_check_warn_turns_owner_gaps_into_warnings` | passed | 6.93 |
| test_dm0_probe | `test_xlsx_table_read_by_name_gives_same_keys_as_csv` | passed | 12.70 |
| test_dm0_probe | `test_window_falls_back_to_report_range_table` | passed | 6.81 |
| test_dm0_probe | `test_data_model_only_workbook_is_explained` | passed | 5.38 |
| test_dm0_probe | `test_part_size_limit_is_enforced_while_streaming` | passed | 14.10 |
| test_dm0_probe | `test_renamed_non_zip_is_file_type` | passed | 1.93 |
| test_dm0_probe | `test_missing_column_is_structure_changed_even_without_strict` | passed | 2.26 |
| test_dm0_probe | `test_inconsistent_window_columns` | passed | 1.67 |
| test_dm0_probe | `test_usage_errors_exit_2` | passed | 3.23 |
| test_dm0_probe | `test_inline_definition_without_db` | passed | 1.61 |
| test_dm0_probe | `test_record_rules` | passed | 0.01 |
| test_dm1_masters | `test_employee_upload_preview_commit_and_undo` | passed | 4.19 |
| test_dm1_masters | `test_undo_refused_after_a_later_edit_or_use` | passed | 4.33 |
| test_dm1_masters | `test_sensitive_change_needs_a_tick_and_reason` | passed | 4.89 |
| test_dm1_masters | `test_rules_deleted_keys_duplicates_and_owners` | passed | 4.96 |
| test_dm1_masters | `test_sector_insert_cannot_be_undone` | passed | 4.34 |
| test_dm1_masters | `test_lookups_are_master_admin_only_and_live_in_master_db` | passed | 4.95 |
| test_dm1_masters | `test_permissions_and_template` | passed | 5.25 |
| test_dm1_masters | `test_auto_employee_codes_keep_counting_past_999` | passed | 5.06 |
| test_dm1_masters | `test_a_master_batch_cannot_be_re_previewed` | passed | 4.17 |
| test_dm1a_imports | `test_employee_xlsx_reads_from_row_2_and_skips_template_examples` | passed | 3.97 |
| test_dm1a_imports | `test_employee_blank_keeps_value_and_clear_token_clears` | passed | 4.54 |
| test_dm1a_imports | `test_employee_unknown_manager_rejects_only_that_row` | passed | 3.91 |
| test_dm1a_imports | `test_mp_import_rejects_unknown_owner_and_audits` | passed | 4.88 |
| test_dm1a_imports | `test_mp_import_blank_cells_keep_values_and_unchanged_rows_write_no_version` | passed | 4.60 |
| test_dm1a_imports | `test_cp_import_unknown_mp_ref_never_detaches` | passed | 4.78 |
| test_dm1a_imports | `test_perf_import_is_atomic_per_file` | passed | 4.94 |
| test_dm1a_imports | `test_import_simple_keeps_same_month_rule_and_rejects_bad_rows` | passed | 4.51 |
| test_dm1a_imports | `test_row_cap_applies_to_legacy_imports` | passed | 4.31 |
| test_dm1a_imports | `test_an_import_that_leaves_an_mp_off_100_is_refused_whole` | passed | 4.49 |
| test_dm1a_imports | `test_a_third_cp_that_carries_no_weight_is_refused_too` | passed | 4.30 |
| test_dm1a_imports | `test_an_import_that_rebalances_a_whole_mp_in_one_file_is_accepted` | passed | 4.39 |
| test_dm1a_imports | `test_the_managing_point_a_cp_leaves_is_checked_too` | passed | 4.75 |
| test_dm2_relations | `test_add_owner_with_valid_from_and_primary_then_undo` | passed | 5.11 |
| test_dm2_relations | `test_backdating_refuses_overlap_and_later_dates` | passed | 5.09 |
| test_dm2_relations | `test_remove_owner_closes_the_assignment_including_emp_cps` | passed | 5.14 |
| test_dm2_relations | `test_employee_links_and_one_primary_location` | passed | 4.87 |
| test_dm2_relations | `test_primary_owner_action` | passed | 4.73 |
| test_dm2_relations | `test_undo_of_a_removed_primary_link_restores_the_flag` | passed | 5.01 |
| test_dm3_datasets | `test_first_import_reupload_and_reorder` | passed | 5.95 |
| test_dm3_datasets | `test_update_keeps_history_and_new_rows_are_added` | passed | 5.32 |
| test_dm3_datasets | `test_duplicate_keys_block_commit` | passed | 4.68 |
| test_dm3_datasets | `test_rejected_rows_are_skipped_and_downloadable` | passed | 4.54 |
| test_dm3_datasets | `test_missing_is_window_scoped_and_cleared_on_return` | passed | 5.55 |
| test_dm3_datasets | `test_undo_then_reactivation_needs_a_tick` | passed | 5.34 |
| test_dm3_datasets | `test_stale_preview_is_refused` | passed | 4.69 |
| test_dm3_datasets | `test_insert_only_and_one_dataset_per_cp` | passed | 4.62 |
| test_dm3_datasets | `test_committing_marker_blocks_writes_and_recovers` | passed | 4.70 |
| test_dm3_datasets | `test_commit_is_idempotent_and_expired_batches_refuse` | passed | 4.71 |
| test_dm3_datasets | `test_row_drop_needs_an_admin` | passed | 4.99 |
| test_dm3_datasets | `test_permissions` | passed | 5.80 |
| test_dm3_datasets | `test_import_file_cli` | passed | 11.55 |
| test_dm3_datasets | `test_structure_change_is_refused` | passed | 4.74 |
| test_dm3_datasets | `test_owner_check_warn_always_resolves_one_employee` | passed | 4.91 |
| test_dm3_datasets | `test_full_replace_keeps_a_record_whose_file_row_was_rejected` | passed | 4.48 |
| test_dm3_perf | `test_200k_rows_within_budget` | skipped | 0.00 |
| test_dm4_derivation | `test_derived_result_equals_hand_count_with_the_95_rule` | passed | 4.10 |
| test_dm4_derivation | `test_moved_record_rederives_both_keys_and_zero_rows_are_removed` | passed | 4.17 |
| test_dm4_derivation | `test_manual_rows_are_never_overwritten` | passed | 4.43 |
| test_dm4_derivation | `test_guard_blocks_every_manual_write_to_a_dataset_cp` | passed | 4.32 |
| test_dm4_derivation | `test_reviewed_months_wait_for_a_tick` | passed | 4.46 |
| test_dm4_derivation | `test_full_replacement_needs_confirmation_and_backs_up` | passed | 4.56 |
| test_dm4_derivation | `test_drill_through_lists_every_record_and_respects_staff` | passed | 4.05 |
| test_dm4_derivation | `test_ownership_backdating` | passed | 4.17 |
| test_dm4_derivation | `test_every_perf_writer_is_guarded` | passed | 0.91 |
| test_od16_analytics | `test_by_location_and_by_sector_use_the_masters` | passed | 4.60 |
| test_od16_analytics | `test_an_old_fy_reports_what_was_owed_rather_than_nothing` | passed | 4.95 |
| test_phase0 | `test_sec01_factory_password_forces_change` | passed | 7.70 |
| test_phase0 | `test_sec01_fresh_install_creates_no_admin` | passed | 4.08 |
| test_phase0 | `test_change_password_rules_inline` | passed | 4.83 |
| test_phase0 | `test_master_admins_flagged_by_migration` | passed | 4.82 |
| test_phase0 | `test_csrf_required_on_mutations` | passed | 4.34 |
| test_phase0 | `test_logout_is_a_post_with_csrf` | passed | 4.23 |
| test_phase0 | `test_server_rendered_pages_sign_out_with_their_form_token` | passed | 4.60 |
| test_phase0 | `test_find_backup_refuses_a_path_outside_the_backup_dir` | passed | 4.44 |
| test_phase0 | `test_session_cookie_flags` | passed | 4.64 |
| test_phase0 | `test_problem_json_and_no_cors` | passed | 4.44 |
| test_phase0 | `test_generic_500_hides_exception` | passed | 3.73 |
| test_phase0 | `test_sec02_lockout_and_shared_ip` | passed | 5.21 |
| test_phase0 | `test_admin_clear_lock` | passed | 5.70 |
| test_phase0 | `test_db01_new_department_employee_and_entry` | passed | 4.34 |
| test_phase0 | `test_master_admin_without_department_gets_dept_required` | passed | 3.89 |
| test_phase0 | `test_no_positional_inserts` | passed | 0.05 |
| test_phase0 | `test_single_get_master_conn` | passed | 0.01 |
| test_phase0 | `test_user_created_after_migration_0002` | passed | 3.98 |
| test_phase0 | `test_failed_migration_leaves_db_unchanged` | passed | 3.89 |
| test_phase0 | `test_legacy_db_migrates_with_empty_schema_diff` | passed | 0.50 |
| test_phase0 | `test_duplicate_precheck_aborts` | passed | 0.07 |
| test_phase0 | `test_migrate_lock_times_out` | passed | 4.53 |
| test_phase0 | `test_backup_change_restore` | passed | 5.06 |
| test_phase0 | `test_backup_rotation_keeps_pinned` | passed | 4.77 |
| test_phase0 | `test_restore_refused_while_app_running` | passed | 4.87 |
| test_phase0 | `test_restore_failure_on_second_rename_is_all_or_nothing` | passed | 5.27 |
| test_phase0 | `test_staged_restore_rejections_and_failure_folder` | passed | 5.04 |
| test_phase0 | `test_staged_restore_success_via_api` | passed | 5.09 |
| test_phase0 | `test_health_master_only_and_no_secret` | passed | 4.78 |
| test_phase0 | `test_tools_exit_codes` | passed | 14.06 |
| test_phase0 | `test_migrate_dry_run_does_not_touch_originals` | passed | 6.54 |
| test_phase0 | `test_error_codes_documented` | passed | 0.01 |
| test_phase1 | `test_every_route_has_a_policy` | passed | 0.00 |
| test_phase1 | `test_every_accepted_method_has_a_policy` | passed | 0.00 |
| test_phase1 | `test_login_only_routes_are_read_only_or_self_scoped` | passed | 0.00 |
| test_phase1 | `test_index_has_no_bare_fetch` | passed | 0.04 |
| test_phase1 | `test_inline_handler_arguments_survive_quotes_and_angle_brackets` | passed | 0.40 |
| test_phase1 | `test_no_replace_or_ignore_on_perf` | passed | 0.01 |
| test_phase1 | `test_authz_staff_cannot_edit_master_data_or_delete` | passed | 4.29 |
| test_phase1 | `test_authz_perf_delete_paths_need_capability` | passed | 5.08 |
| test_phase1 | `test_authz_escalation_rules` | passed | 4.50 |
| test_phase1 | `test_department_isolation` | passed | 5.21 |
| test_phase1 | `test_staff_read_scope` | passed | 5.18 |
| test_phase1 | `test_reused_emp_code_does_not_widen_scope` | passed | 4.31 |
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
| test_phase1 | `test_cal_out_of_range_rejected` | passed | 4.60 |
| test_phase1 | `test_date_fy_mismatch` | passed | 4.90 |
| test_phase1 | `test_lock_blocks_every_write_path` | passed | 5.08 |
| test_phase1 | `test_whole_fy_delete_rules` | passed | 4.35 |
| test_phase1 | `test_add_mode_accumulates_and_replace_needs_perf_edit` | passed | 4.78 |
| test_phase1 | `test_staff_ownership_and_link` | passed | 4.89 |
| test_phase1 | `test_admin_without_link_can_enter` | passed | 4.17 |
| test_phase1 | `test_closed_and_deleted_cp_reject` | passed | 3.97 |
| test_phase1 | `test_idempotency_replay_and_reuse` | passed | 4.12 |
| test_phase1 | `test_conc01_twelve_concurrent_adds` | passed | 5.30 |
| test_phase1 | `test_parallel_same_idempotency_key_writes_once` | passed | 4.98 |
| test_phase1 | `test_busy_returns_503` | passed | 4.86 |
| test_phase1 | `test_cross_department_contention_returns_busy` | passed | 5.00 |
| test_phase1 | `test_audit_failure_rolls_back_delete` | passed | 4.38 |
| test_phase1 | `test_perf_put_moves_key_and_rejects_collision` | passed | 4.24 |
| test_phase1 | `test_imports_skip_existing_and_simple_reject_for_non_editor` | passed | 4.46 |
| test_phase1 | `test_md01_cp_delete_keeps_history_and_restore` | passed | 5.06 |
| test_phase1 | `test_md04_duplicate_ref_rejected` | passed | 4.78 |
| test_phase1 | `test_restore_is_audited` | passed | 4.63 |
| test_phase1 | `test_md02_md03_creator_publish` | passed | 5.28 |
| test_phase1 | `test_imp03_employee_reimport_keeps_id` | passed | 6.16 |
| test_phase1 | `test_department_delete_deactivates` | passed | 5.30 |
| test_phase1 | `test_layouts_keyed_by_session_user` | passed | 4.38 |
| test_phase1 | `test_hist01_cp_target_change_versioned` | passed | 4.47 |
| test_phase1 | `test_closed_assignment_stops_submission` | passed | 4.92 |
| test_phase1 | `test_transfer_moves_person_and_keeps_history` | passed | 4.36 |
| test_phase1 | `test_transfer_failure_leaves_all_three_dbs_unchanged` | passed | 4.44 |
| test_phase1 | `test_transfer_to_inactive_department_rejected` | passed | 4.47 |
| test_phase1 | `test_health_reports_no_assignment_mismatch` | passed | 4.57 |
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
| test_phase2 | `test_the_migration_seeds_a_direction_and_flags_every_one_for_review` | passed | 4.11 |
| test_phase2 | `test_every_backfilled_cp_starts_with_an_unset_tolerance_and_no_weight` | passed | 3.97 |
| test_phase2 | `test_a_backfilled_cp_cannot_be_scored_until_its_tolerance_is_set` | passed | 3.80 |
| test_phase2 | `test_the_migration_parses_a_target_once_and_reports_what_it_cannot_read` | passed | 3.73 |
| test_phase2 | `test_running_the_migration_again_changes_nothing` | passed | 3.82 |
| test_phase2 | `test_a_cp_created_today_already_carries_its_scoring_rule` | passed | 4.18 |
| test_phase2 | `test_load_joins_each_row_to_the_cp_definition_that_scores_it` | passed | 4.18 |
| test_phase2 | `test_a_row_whose_cp_was_deleted_still_appears_and_is_not_scored` | passed | 3.90 |
| test_phase2 | `test_expected_periods_follow_the_cp_frequency` | passed | 0.00 |
| test_phase2 | `test_a_quarterly_cp_is_satisfied_by_a_result_in_any_month_of_the_quarter` | passed | 3.56 |
| test_phase2 | `test_a_month_with_no_result_becomes_a_missing_row_carrying_its_group_fields` | passed | 3.87 |
| test_phase2 | `test_an_assignment_that_starts_midyear_is_not_missing_before_it_existed` | passed | 3.86 |
| test_phase2 | `test_not_submitting_anything_yields_no_score_rather_than_a_full_one` | passed | 3.65 |
| test_phase2 | `test_the_same_employee_shows_one_figure_whichever_grouping_asks` | passed | 4.19 |
| test_phase2 | `test_record_volume_does_not_move_the_figure` | passed | 4.25 |
| test_phase2 | `test_months_roll_up_as_the_equal_mean_of_their_cells` | passed | 3.60 |
| test_phase2 | `test_grouping_by_cp_needs_no_weights_and_counts_every_row_equally` | passed | 3.73 |
| test_phase2 | `test_a_half_weighted_mp_waits_for_its_weights_instead_of_being_guessed` | passed | 3.79 |
| test_phase2 | `test_period_keys_sort_in_bs_month_order_not_alphabetically` | passed | 3.62 |
| test_phase2 | `test_the_page_holds_no_rag_thresholds_of_its_own` | passed | 0.02 |
| test_phase2 | `test_converted_reports_hold_no_percentage_formula_of_their_own` | passed | 0.01 |
| test_phase2 | `test_one_employee_shows_the_same_figure_on_every_converted_report` | passed | 4.14 |
| test_phase2 | `test_a_report_shows_the_score_and_the_submission_rate_together` | passed | 3.85 |
| test_phase2 | `test_no_volume_or_status_share_formula_survives_in_app_py` | passed | 0.08 |
| test_phase2 | `test_a_staff_report_names_no_colleague_through_their_missing_months` | passed | 4.23 |
| test_phase2 | `test_the_page_holds_no_roll_up_formula_of_its_own` | passed | 0.04 |
| test_phase2 | `test_the_page_asks_only_for_analytics_routes_that_exist` | passed | 0.01 |
| test_phase2 | `test_a_month_filed_in_full_is_not_reported_as_half_submitted` | passed | 4.21 |
| test_phase2 | `test_every_grouping_returns_the_outcome_counts_with_the_figure` | passed | 3.86 |
| test_phase2 | `test_a_profile_shows_the_owner_s_own_figure_for_an_mp_not_the_department_s` | passed | 3.88 |
| test_phase2 | `test_the_mp_master_no_longer_derives_a_percentage_from_its_typed_counts` | passed | 3.73 |
| test_phase2 | `test_every_figure_producing_route_answers_with_the_policy_figures` | passed | 3.76 |
| test_phase2 | `test_a_report_with_no_fy_filter_still_knows_what_was_missing` | passed | 3.78 |
| test_phase2 | `test_a_saved_result_is_scored_by_its_cp_not_by_the_deleted_guess` | passed | 3.45 |
| test_phase2 | `test_an_entry_with_no_actual_is_stored_unscored_rather_than_as_a_zero` | passed | 3.88 |
| test_phase2 | `test_a_cp_with_no_tolerance_records_the_result_and_scores_nothing` | passed | 3.67 |
| test_phase2 | `test_an_accumulated_month_is_judged_by_the_same_rule_as_a_first_entry` | passed | 3.66 |
| test_phase2 | `test_a_cp_cannot_be_created_without_a_tolerance` | passed | 3.38 |
| test_phase2 | `test_a_cp_cannot_be_created_without_a_direction` | passed | 3.57 |
| test_phase2 | `test_a_tolerance_of_zero_is_a_real_answer_and_not_a_blank` | passed | 3.69 |
| test_phase2 | `test_a_range_cp_needs_both_of_its_bounds` | passed | 3.79 |
| test_phase2 | `test_editing_a_title_keeps_the_cp_s_scoring_definition` | passed | 3.71 |
| test_phase2 | `test_weights_that_do_not_total_one_hundred_are_refused_with_the_sum_named` | passed | 3.48 |
| test_phase2 | `test_a_cp_joining_a_weighted_mp_must_say_what_its_share_is` | passed | 3.67 |
| test_phase2 | `test_a_new_cp_from_excel_must_arrive_scoreable` | passed | 3.67 |
| test_phase2 | `test_no_entry_path_keeps_a_status_formula_of_its_own` | passed | 0.03 |
| test_phase2 | `test_the_dry_run_reports_every_change_and_writes_nothing` | passed | 4.07 |
| test_phase2 | `test_apply_refuses_while_a_live_cp_has_no_tolerance` | passed | 3.96 |
| test_phase2 | `test_apply_writes_the_figures_behind_a_pinned_backup` | passed | 4.89 |
| test_phase2 | `test_review_names_every_cp_still_waiting_on_a_decision` | passed | 4.35 |
| test_phase2 | `test_a_tolerance_the_owner_has_set_no_longer_counts_as_unset` | passed | 1.57 |
| test_phase2 | `test_an_unset_tolerance_still_blocks_once_whatever_the_migration_noted` | passed | 1.29 |
| test_phase2 | `test_the_provisional_banner_states_what_is_outstanding_and_then_clears` | passed | 4.40 |
| test_phase2 | `test_the_dry_run_names_the_rows_whose_stored_verdict_it_would_replace` | passed | 4.08 |
| test_phase2 | `test_the_banner_does_not_stay_up_for_a_cp_the_rescore_cannot_fix` | passed | 4.85 |
| test_phase2 | `test_an_override_is_recorded_as_one_and_survives_a_rescore` | passed | 5.15 |
| test_phase2 | `test_a_status_from_before_the_marker_is_reported_not_quietly_replaced` | passed | 4.00 |
| test_phase2 | `test_repeat_failures_counts_failures_not_unfiled_months` | passed | 3.67 |
| test_phase3 | `test_the_verdict_and_the_lifecycle_are_separate_columns` | passed | 3.25 |
| test_phase3 | `test_a_new_result_is_submitted_and_counted_at_once` | passed | 3.52 |
| test_phase3 | `test_a_draft_is_saved_without_being_filed` | passed | 3.59 |
| test_phase3 | `test_only_a_non_compliant_result_enters_review` | passed | 3.52 |
| test_phase3 | `test_needs_review_follows_the_current_verdict_not_the_one_at_submission` | passed | 3.35 |
| test_phase3 | `test_the_reviewer_is_the_owner_s_manager` | passed | 3.29 |
| test_phase3 | `test_someone_with_no_manager_is_reviewed_by_the_other_heads` | passed | 4.03 |
| test_phase3 | `test_a_colleague_cannot_review_and_the_owner_cannot_approve` | passed | 3.73 |
| test_phase3 | `test_every_transition_refuses_a_state_it_cannot_leave` | passed | 3.42 |
| test_phase3 | `test_a_rejection_needs_a_reason_and_an_amendment_reopens_the_cycle` | passed | 3.35 |
| test_phase3 | `test_rewriting_a_result_stales_its_sign_off` | passed | 4.69 |
| test_phase3 | `test_results_that_predate_the_workflow_are_submitted_not_approved` | passed | 3.69 |
| test_phase3 | `test_no_reported_figure_changes` | passed | 2.73 |
| test_phase3 | `test_reviewed_by_is_the_exact_inverse_of_reviewers_for` | passed | 2.02 |
| test_phase3 | `test_the_queue_names_only_the_failures_this_reviewer_may_act_on` | passed | 1.97 |
| test_phase3 | `test_a_staff_reviewer_sees_their_reports_failures_and_no_one_else_s` | passed | 2.03 |
| test_phase3 | `test_a_staff_member_who_reviews_nobody_has_an_empty_queue` | passed | 1.89 |
| test_phase3 | `test_a_user_with_no_employee_link_reviews_nothing` | passed | 1.95 |
| test_phase3 | `test_a_colleague_is_refused_over_http_not_only_in_the_service` | passed | 2.01 |
| test_phase3 | `test_the_route_gate_does_not_decide_which_transition_is_allowed` | passed | 1.93 |
| test_phase3 | `test_a_rejection_round_trip_works_end_to_end` | passed | 2.19 |
| test_phase3 | `test_every_transition_is_written_to_the_audit_trail` | passed | 2.57 |
| test_phase3 | `test_the_queue_follows_the_verdict_in_both_directions` | passed | 4.07 |
| test_phase3 | `test_a_rewrite_after_approval_sends_the_result_back_for_review` | passed | 4.14 |
| test_phase3 | `test_a_locked_year_refuses_a_transition` | passed | 3.76 |
| test_phase3 | `test_only_an_approver_sees_the_department_backlog` | passed | 3.59 |
| test_phase3 | `test_the_department_backlog_counts_this_year_s_unsigned_failures` | passed | 2.66 |
| test_phase3 | `test_a_signed_off_failure_leaves_the_backlog_but_stays_a_failure` | passed | 3.94 |
| test_phase3 | `test_a_deadline_is_counted_from_the_end_of_the_bs_month` | passed | 3.37 |
| test_phase3 | `test_the_calendar_names_every_expected_bucket_with_its_due_date` | passed | 3.85 |
| test_phase3 | `test_a_result_is_late_or_on_time_against_its_own_window` | passed | 4.59 |
| test_phase3 | `test_a_quarterly_cp_is_owed_once_and_is_due_after_its_quarter_ends` | passed | 4.05 |
| test_phase3 | `test_changing_the_window_changes_what_is_late_and_rewrites_no_result` | passed | 4.34 |
| test_phase3 | `test_the_window_is_validated_and_is_not_a_staff_setting` | passed | 4.54 |
| test_phase3 | `test_the_calendar_shows_a_staff_user_only_their_own_rows` | passed | 3.99 |
| test_phase3_evidence | `test_a_file_is_attached_read_back_and_never_stored_under_its_own_name` | passed | 4.60 |
| test_phase3_evidence | `test_a_kind_of_file_that_is_not_evidence_is_refused_and_leaves_nothing` | passed | 4.09 |
| test_phase3_evidence | `test_an_upload_over_the_limit_is_refused_by_what_was_read_not_what_was_claimed` | passed | 4.14 |
| test_phase3_evidence | `test_evidence_is_removed_with_its_bytes_and_leaves_the_record_behind` | passed | 4.15 |
| test_phase3_evidence | `test_evidence_goes_on_your_own_result_and_a_colleague_cannot_see_it` | passed | 4.24 |
| test_phase3_evidence | `test_a_locked_year_refuses_an_attachment_but_not_a_read` | passed | 3.98 |
| test_phase3_evidence | `test_a_backup_carries_the_evidence_tree_with_its_own_checksum` | passed | 4.01 |
| test_phase3_evidence | `test_a_restore_puts_the_evidence_tree_back_as_it_was` | passed | 4.44 |
| test_phase3_evidence | `test_a_backup_that_predates_evidence_leaves_the_live_tree_alone` | passed | 4.79 |
| test_phase3_evidence | `test_an_evidence_archive_that_escapes_its_directory_is_rejected` | passed | 4.25 |
| test_phase3_evidence | `test_a_staged_restore_accepts_the_archive_and_checks_it` | passed | 4.18 |
| test_phase3_evidence | `test_the_accepted_kinds_are_a_whitelist_not_a_blacklist` | passed | 3.27 |
| test_scheduled_backup | `test_a_day_without_one_is_due_and_a_day_with_one_is_not` | passed | 3.42 |
| test_scheduled_backup | `test_nothing_is_due_before_the_hour_or_when_it_is_turned_off` | passed | 3.51 |
| test_scheduled_backup | `test_only_a_scheduled_backup_counts_as_the_scheduled_one` | passed | 3.48 |
| test_scheduled_backup | `test_a_restart_catches_up_rather_than_skipping_the_day` | passed | 3.44 |
| test_scheduled_backup | `test_run_daily_takes_exactly_one_backup_a_day_and_it_rotates` | passed | 3.58 |
| test_scheduled_backup | `test_the_backup_it_takes_is_a_real_one_evidence_and_all` | passed | 3.78 |
| test_scheduled_backup | `test_a_time_that_is_not_a_time_stops_the_app_rather_than_guessing` | passed | 3.23 |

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
