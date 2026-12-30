"""Capabilities, roles and the route policy (plan 1.6, OD6).

Every Flask endpoint has exactly one policy entry:
  PUBLIC            no login (login page, static files)
  LOGIN_ONLY        any signed-in user, including one flagged must_change_password
                    (read-only, or limited to the user's own data)
  {METHOD: cap}     the capability required per HTTP method

tests/test_routes.py fails if any route has no entry, so no future route can
ship unprotected. tab_permissions controls UI tab visibility only; the server
never reads it for authorisation.
"""
from flask import session

PUBLIC = 'PUBLIC'
LOGIN_ONLY = 'LOGIN_ONLY'
# required_for() returns this when a route accepts a method its policy does not list:
# auth_guard denies it, so a method added to a route cannot ship unprotected.
METHOD_NOT_IN_POLICY = 'method.not_allowed'

# Stored role value -> system role. Stored values are kept for compatibility.
ROLE_ALIASES = {'moderator': 'dept_head', 'user': 'staff'}
SYSTEM_ROLES = ['master_admin', 'dept_admin', 'dept_head', 'management_viewer', 'staff']
ASSIGNABLE_ROLES = ['master_admin', 'dept_admin', 'moderator', 'management_viewer', 'user']

_BASE = {'data.read', 'reports.view', 'layouts.own'}
# perf.review opens the review route; `employees.manager_id` decides which results
# (workflow policy 3.2, OD-W1 a). Staff hold it because a team lead is often a staff
# user, and the relationship check refuses every result to someone who manages nobody.
ROLE_CAPS = {
    'staff': _BASE | {'perf.submit.own', 'perf.review'},
    'management_viewer': set(_BASE),
    'dept_head': _BASE | {'perf.submit.own', 'perf.submit.any', 'perf.edit', 'perf.import',
                          'mpcp.edit', 'assign.manage', 'perf.review', 'perf.approve'},
    'dept_admin': _BASE | {'perf.submit.own', 'perf.submit.any', 'perf.edit', 'perf.delete',
                           'perf.import', 'mpcp.edit', 'assign.manage', 'fy.manage',
                           'users.manage', 'history.restore', 'datasets.manage', 'masters.import',
                           'perf.review', 'perf.approve'},
}
ROLE_CAPS['master_admin'] = set().union(*ROLE_CAPS.values()) | {
    'fy.lock', 'fy.delete', 'departments.manage', 'masters.manage', 'audit.view',
    'system.admin', 'users.manage_all', 'hard.delete', 'employees.transfer'}

# Who holds a capability by default (used in error messages: "ask your ...").
GRANTED_BY = {
    'perf.edit': 'dept_admin', 'perf.delete': 'dept_admin', 'perf.import': 'dept_head',
    'perf.submit.any': 'dept_head', 'mpcp.edit': 'dept_head', 'assign.manage': 'dept_head',
    'fy.manage': 'dept_admin', 'fy.lock': 'master_admin', 'fy.delete': 'master_admin',
    'users.manage': 'dept_admin', 'history.restore': 'dept_admin', 'hard.delete': 'master_admin',
    'departments.manage': 'master_admin', 'masters.manage': 'master_admin',
    'audit.view': 'master_admin', 'system.admin': 'master_admin',
    'perf.review': 'the owner\'s manager', 'perf.approve': 'the department head',
    'employees.transfer': 'master_admin', 'perf.submit.own': 'staff', 'datasets.manage': 'dept_admin', 'masters.import': 'dept_admin',
}

R, W = 'data.read', 'mpcp.edit'
RV = 'reports.view'


def _rw(read=R, write=W, methods=('POST',)):
    p = {'GET': read}
    for m in methods:
        p[m] = write
    return p


POLICY = {
    'static': PUBLIC, 'login': PUBLIC, 'logout': LOGIN_ONLY,
    'index': LOGIN_ONLY, 'change_password_page': LOGIN_ONLY, 'change_password': LOGIN_ONLY,
    'auth_me': LOGIN_ONLY, 'sample_file': LOGIN_ONLY, 'masters_api_get': LOGIN_ONLY,
    'masters_by_category': LOGIN_ONLY, 'get_tab_permissions': LOGIN_ONLY,
    'calendar_api': LOGIN_ONLY, 'bs_today': LOGIN_ONLY, 'fy_from_date': LOGIN_ONLY,
    'errors_doc': LOGIN_ONLY, 'release_note_seen': LOGIN_ONLY,

    # department master data
    'employees_api': _rw(), 'employees_photos': {'GET': R},
    'employee_photo': {'POST': 'photo.self_or_edit', 'DELETE': 'photo.self_or_edit'},
    'employee_api': {'PUT': W, 'DELETE': W}, 'employee_restore': {'POST': 'history.restore'},
    'emp_links': _rw(write='assign.manage'), 'employees_template': {'GET': R},
    'import_employees': {'POST': 'masters.import'}, 'employees_bulk_delete': {'POST': W},
    'employee_transfer': {'POST': 'employees.transfer', 'GET': 'employees.transfer'},
    'mps_api': _rw(), 'mp_api': {'PUT': W, 'DELETE': W}, 'mp_restore': {'POST': 'history.restore'},
    'import_mps_excel': {'POST': 'masters.import'}, 'mp_excel_template': {'GET': R}, 'mps_bulk_delete': {'POST': W},
    'cps_api': _rw(), 'cp_api': {'PUT': W, 'DELETE': W}, 'cp_restore': {'POST': 'history.restore'},
    'import_cps_excel': {'POST': 'masters.import'}, 'cp_excel_template': {'GET': R}, 'cps_bulk_delete': {'POST': W},
    'item_versions': {'GET': R},
    'roles_api': _rw(), 'role_api': {'PUT': W, 'DELETE': W},
    'sectors_api': _rw(), 'sector_api': {'PUT': W, 'DELETE': W},
    'locations_api': _rw(), 'location_api': {'PUT': W, 'DELETE': W},
    'cascade_links_api': _rw(write='assign.manage'),
    'cascade_link_detail': {'PUT': 'assign.manage', 'DELETE': 'assign.manage'},
    'cascade_api': _rw(write='assign.manage'), 'cascade_del': {'DELETE': 'assign.manage'},
    'cascade_tree': {'GET': R}, 'cascade_assign': {'POST': 'assign.manage'},
    'cascade_mpcp': {'GET': R}, 'org_tree': {'GET': R}, 'org_move': {'POST': 'assign.manage'},
    'org_assign_mp': {'POST': 'assign.manage'}, 'org_assign_cp': {'POST': 'assign.manage'},
    'assignments_api': {'GET': R},

    # MPCP Creator
    'mpcp_publish': {'POST': W}, 'mpcp_set_status': {'POST': W}, 'hod_cascade_publish': {'POST': W},
    'hod_rollup': {'GET': RV}, 'mpcp_lookup': {'GET': R}, 'mpcp_export_draft': {'POST': R},
    'mpcp_export_published': {'GET': R}, 'mpcp_export_template': {'GET': R},
    'mpcp_upload_excel': {'POST': W},

    # financial years and performance
    'cache_api': {'GET': R, 'POST': 'fy.manage'}, 'clear_cache': {'POST': 'fy.delete'},
    'toggle_lock': {'POST': 'fy.lock'}, 'delete_cache': {'DELETE': 'fy.delete'},
    'fy_lock_history': {'GET': R},
    'perf_api': {'GET': RV, 'POST': 'perf.submit.own'}, 'perf_quick': {'POST': 'perf.submit.own'},
    'perf_current': {'GET': RV},
    'perf_record': {'PUT': 'perf.edit', 'DELETE': 'perf.delete'},
    'perf_bulk_delete': {'POST': 'perf.delete'}, 'perf_bulk_delete_fy': {'POST': 'fy.delete'},
    'import_perf': {'POST': 'perf.import'}, 'import_perf_simple': {'POST': 'perf.import'},
    # DM-3 datasets and import engine (MPCP_DATA_MANAGEMENT_PLAN.md F, C.9)
    'datasets_api': {'GET': 'data.read', 'POST': 'datasets.manage'},
    'dataset_api': {'GET': 'data.read', 'PUT': 'datasets.manage'},
    'dataset_deactivate': {'POST': 'datasets.manage'},
    'dataset_expected_columns': {'GET': 'perf.import'},
    'dataset_missing': {'GET': 'perf.import'},
    'dataset_records_deactivate': {'POST': 'datasets.manage'},
    'imports_preview': {'POST': 'perf.import'},
    'imports_list': {'GET': 'perf.import'},
    'imports_pending_review_count': {'GET': 'datasets.manage'},
    'import_detail': {'GET': 'perf.import'},
    'import_rejected_csv': {'GET': 'perf.import'},
    'import_commit': {'POST': 'perf.import'},
    'import_repreview': {'POST': 'perf.import'},
    'import_decisions': {'PUT': 'perf.import'},
    'import_submit_review': {'POST': 'perf.import'},
    'import_undo': {'POST': 'perf.import'},
    'imports_template': {'GET': 'data.read'},
    # DM-4 derived results
    'dataset_records': {'GET': 'reports.view'}, 'dataset_records_csv': {'GET': 'reports.view'},
    'dataset_conflicts': {'GET': 'datasets.manage'},
    'dataset_conflict_resolve': {'POST': 'datasets.manage'},
    'dataset_conflicts_resolve_bulk': {'POST': 'datasets.manage'},
    'dataset_conflict_release': {'POST': 'datasets.manage'},
    'dataset_held': {'GET': 'perf.import'},
    'dataset_held_rederive': {'POST': 'datasets.manage'},
    'dataset_recompute': {'POST': 'datasets.manage'},
    'cp_owner_valid_from': {'POST': 'assign.manage'},
    'cp_primary_owner': {'POST': 'assign.manage'},
    'perf_simple_template': {'GET': R}, 'perf_template': {'GET': R}, 'export_perf': {'GET': RV},
    'perf_exceptions': {'GET': RV},
    # The review queue shows a person only what they may act on, so reading it
    # needs no more than filing a result. Which capability each transition needs
    # is workflow_service.TRANSITIONS — perf.submit.own to submit, perf.review to
    # take or reject, perf.approve to approve, perf.edit to amend — and
    # assert_can enforces it there, with the relationship, for every action. One
    # entry per route is this table's contract; the per-action rule cannot live
    # here without being written down twice (workflow policy 3.2).
    'workflow_queue': {'GET': 'perf.submit.own'},
    'workflow_transition': {'POST': 'perf.submit.own'},
    # the calendar shows what the reader is owed, scoped like every other report;
    # the window is a department's own policy number, so whoever manages its
    # periods sets it (workflow policy 3.6, OD-W5 a)
    'workflow_calendar': {'GET': RV},
    'workflow_window': {'GET': R, 'PUT': 'fy.manage'},
    # evidence is optional on any result and required on none (OD-W6 a), so
    # attaching needs no more than filing: the route then checks it is your own
    # result, or that you may edit anyone's
    'perf_evidence': {'GET': RV, 'POST': 'perf.submit.own'},
    'evidence_file': {'GET': RV, 'DELETE': 'perf.submit.own'},

    # analytics, dashboards, exports
    'analytics_summary': {'GET': RV}, 'analytics_widget': {'GET': RV}, 'employee_trend': {'GET': RV},
    'analytics_by_location': {'GET': RV}, 'analytics_by_sector': {'GET': RV},
    'dashboard_layouts': {'GET': 'layouts.own', 'POST': 'layouts.own'},
    'delete_dashboard_layout': {'DELETE': 'layouts.own'},
    'export_org_tree_html': {'GET': RV}, 'export_employee_mpcp_excel': {'GET': RV},
    'export_team_mpcp_excel': {'GET': RV}, 'export_sector_summary_excel': {'GET': RV},
    'export_employee_mpcp_html': {'GET': RV},

    # master.db administration
    'switch_dept': {'POST': 'departments.manage'},
    'departments_api': {'GET': 'departments.manage', 'POST': 'departments.manage'},
    'department_api': {'PUT': 'departments.manage', 'DELETE': 'departments.manage'},
    'users_api': {'GET': 'users.manage', 'POST': 'users.manage'},
    'user_api': {'PUT': 'users.manage', 'DELETE': 'users.manage'},
    'master_summary': {'GET': 'departments.manage'},
    'masters_api_create': {'POST': 'masters.manage'}, 'masters_api_update': {'PUT': 'masters.manage'},
    'masters_api_delete': {'DELETE': 'masters.manage'},
    'save_tab_permissions': {'POST': 'masters.manage'}, 'get_audit_log': {'GET': 'audit.view'},
    'admin_panel': {'GET': 'users.manage'}, 'admin_create_user': {'POST': 'users.manage'},
    'admin_delete_user': {'POST': 'users.manage_all'}, 'admin_reset_pw': {'POST': 'users.manage'},
    'admin_edit_user': {'POST': 'users.manage'}, 'admin_toggle_user': {'POST': 'users.manage'},
    'admin_clear_lock': {'POST': 'users.manage'},

    # system administration (master_admin)
    'health': {'GET': 'system.admin'}, 'admin_backup': {'GET': 'system.admin', 'POST': 'system.admin'},
    'admin_restore_stage': {'POST': 'system.admin'}, 'admin_migrate_dry_run': {'POST': 'system.admin'},
    'admin_backup_download': {'GET': 'system.admin'},
}

# LOGIN_ONLY routes that mutate, each limited to the signed-in user's own data.
SELF_SCOPED_MUTATIONS = {'change_password_page', 'change_password', 'release_note_seen', 'logout'}


def system_role(stored_role):
    return ROLE_ALIASES.get(stored_role, stored_role)


def caps_for(stored_role):
    return ROLE_CAPS.get(system_role(stored_role), set())


def current_user():
    return session.get('mpcp_user')


def has(cap, user=None):
    u = user or current_user()
    return bool(u) and cap in caps_for(u.get('role'))


def required_for(endpoint, method):
    pol = POLICY.get(endpoint)
    if pol is None or pol in (PUBLIC, LOGIN_ONLY):
        return pol
    if method == 'HEAD':
        method = 'GET'
    if method == 'OPTIONS':
        return LOGIN_ONLY
    return pol.get(method, METHOD_NOT_IN_POLICY)


def can_manage_user(actor, target_dept, target_role):
    """Escalation rules: only master_admin manages master_admins or other
    departments; dept_admin manages only its own department's non-master users."""
    if system_role(actor.get('role')) == 'master_admin':
        return True
    if system_role(actor.get('role')) != 'dept_admin':
        return False
    return target_dept == actor.get('dept_code') and target_role != 'master_admin'
