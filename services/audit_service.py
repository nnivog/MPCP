"""Audit trail (plan 1.10).

log_audit() writes to master.audit_log. For destructive and replace writes the
caller passes conn= (a department connection with master.db attached as
`master`, inside an open transaction): the audit row then commits or rolls
back with the change, and a failure raises audit_failed so nothing is changed.
For other writes an audit failure is logged to stderr with the request id.
There is no route that edits or deletes audit rows.
"""
import datetime
import json
import sys

from flask import g, has_request_context, request, session

from services.errors import ApiError

# Test seam: set to True to make the next audit write fail.
FAIL_NEXT = False


def _actor():
    if has_request_context():
        u = session.get('mpcp_user') or {}
        return u.get('id', ''), u.get('full_name', 'system'), (u.get('active_dept') or u.get('dept_code') or '')
    return '', 'system', ''


def _jsonish(v):
    if v is None or isinstance(v, str):
        return v
    try:
        return json.dumps(v, default=str, ensure_ascii=False)
    except (TypeError, ValueError):
        return str(v)


def log_audit(action, target_type='', target_id='', detail='', conn=None, dept_code=None,
              entity=None, old=None, new=None, reason=None, master_conn_factory=None):
    global FAIL_NEXT
    actor_id, actor_name, dept = _actor()
    rid = getattr(g, 'request_id', '') if has_request_context() else ''
    ip = (request.remote_addr or '') if has_request_context() else ''
    row = (datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%d %H:%M:%S'), actor_id, actor_name, action,
           target_type, str(target_id), detail, ip, dept_code if dept_code is not None else dept,
           entity or target_type, _jsonish(old), _jsonish(new), reason or '', rid)
    sql = ('INSERT INTO {t}(ts,actor_id,actor_name,action,target_type,target_id,detail,ip,'
           'dept_code,entity,old_value,new_value,reason,request_id) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)')
    if conn is not None:
        try:
            if FAIL_NEXT:
                FAIL_NEXT = False
                raise RuntimeError('injected audit failure')
            conn.execute(sql.format(t='master.audit_log'), row)
        except Exception as e:
            print(f'[audit] FAILED (atomic) request={rid} action={action}: {e}', file=sys.stderr)
            raise ApiError('audit_failed', 'The audit record could not be written, so nothing was changed.')
        return
    try:
        if FAIL_NEXT:
            FAIL_NEXT = False
            raise RuntimeError('injected audit failure')
        mdb = master_conn_factory()
        try:
            mdb.execute(sql.format(t='audit_log'), row)
            mdb.commit()
        finally:
            mdb.close()
    except Exception as e:
        print(f'[audit] FAILED request={rid} action={action}: {e}', file=sys.stderr)
