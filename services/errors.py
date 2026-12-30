"""RFC 9457 problem+json errors with stable codes (plan 1.14, decision d6).

Every error response carries: type (link to docs/errors.md#<code>), title,
status, detail, instance (the request id), plus the extension members `code`,
`details` and `error` (= detail, kept so older UI code reading `.error` works).
"""
import json

from flask import Response, g

TITLES = {
    'bad_request': 'Invalid request',
    'not_found': 'Not found',
    'not_authenticated': 'Sign in required',
    'forbidden_capability': 'Not allowed',
    'password_change_required': 'Password change required',
    'dept_required': 'Select a department',
    'csrf_failed': 'Security check failed',
    'locked_account': 'Account temporarily locked',
    'fy_locked': 'Financial year is locked',
    'fy_not_found': 'Financial year not found',
    'cp_closed': 'Checking point is closed',
    'cp_deleted': 'Checking point is deleted',
    'cp_not_found': 'Checking point not found',
    'emp_not_found': 'Employee not found',
    'not_owner': 'Not an owner of this checking point',
    'wf_bad_transition': 'That step is not possible from here',
    'wf_no_review_needed': 'Only a non-compliant result is reviewed',
    'wf_not_reviewer': 'You are not this person\'s reviewer',
    'wf_not_approver': 'Only a department head approves',
    'evidence_type': 'That kind of file cannot be attached',
    'evidence_too_large': 'That file is too large to attach',
    'tolerance_required': 'Set this checking point\'s tolerance',
    'direction_required': 'Say which way is better for this checking point',
    'weights_invalid': 'The weights under this managing point do not total 100',
    'not_linked': 'Account not linked to an employee',
    'duplicate_key': 'Result already exists',
    'duplicate_ref': 'Reference already exists',
    'duplicate_emp_code': 'Employee code already exists',
    'date_fy_mismatch': 'Date does not match the financial year',
    'date_out_of_range': 'Date outside the supported calendar',
    'invalid_date': 'Invalid date',
    'override_requires_replace': 'Status override needs a correction',
    'idempotency_key_reused': 'Request key reused with different data',
    'audit_failed': 'Audit record could not be written',
    'confirm_mismatch': 'Confirmation text does not match',
    'has_history': 'Item has performance history',
    'department_inactive': 'Department is not active',
    'busy': 'The system is busy',
    'backup_failed': 'Backup failed; nothing was changed',
    'backup_not_found': 'Backup not found',
    'backup_invalid': 'Backup failed verification',
    'restore_rejected': 'Restore file rejected',
    'app_running': 'The app is running',
    'server_error': 'Something went wrong',
}

STATUS = {
    'bad_request': 400, 'not_found': 404, 'not_authenticated': 401, 'forbidden_capability': 403,
    'password_change_required': 403, 'dept_required': 400, 'csrf_failed': 403, 'locked_account': 429,
    'fy_locked': 403, 'fy_not_found': 404, 'cp_closed': 409, 'cp_deleted': 409, 'cp_not_found': 404,
    'emp_not_found': 404, 'not_owner': 403, 'not_linked': 403, 'duplicate_key': 409,
    'duplicate_ref': 409, 'duplicate_emp_code': 409, 'date_fy_mismatch': 400,
    'date_out_of_range': 400, 'invalid_date': 400, 'override_requires_replace': 400,
    'tolerance_required': 400, 'direction_required': 400, 'weights_invalid': 400,
    'wf_bad_transition': 409, 'wf_no_review_needed': 409, 'wf_not_reviewer': 403,
    'wf_not_approver': 403, 'reason_required': 400,
    'evidence_type': 400, 'evidence_too_large': 413,
    'idempotency_key_reused': 422, 'audit_failed': 500, 'confirm_mismatch': 400,
    'has_history': 409, 'department_inactive': 409, 'busy': 503, 'backup_failed': 500,
    'backup_not_found': 404, 'backup_invalid': 400, 'restore_rejected': 400, 'app_running': 409,
    'server_error': 500,
}


class ApiError(Exception):
    def __init__(self, code, detail=None, status=None, **details):
        super().__init__(detail or code)
        self.code = code
        self.status = status or STATUS.get(code, 400)
        self.detail = detail or TITLES.get(code, code)
        self.details = details


def problem(code, detail=None, status=None, **details):
    status = status or STATUS.get(code, 400)
    rid = getattr(g, 'request_id', '') if _has_ctx() else ''
    body = {
        'type': f'/docs/errors.md#{code}',
        'title': TITLES.get(code, code.replace('_', ' ').capitalize()),
        'status': status,
        'detail': detail or TITLES.get(code, code),
        'instance': rid,
        'code': code,
        'details': details,
        'error': detail or TITLES.get(code, code),
    }
    resp = Response(json.dumps(body), status=status, mimetype='application/problem+json')
    if code == 'busy':
        resp.headers['Retry-After'] = '1'
    return resp


def from_exc(e):
    return problem(e.code, e.detail, e.status, **e.details)


def _has_ctx():
    try:
        g.get('x')
        return True
    except RuntimeError:
        return False
