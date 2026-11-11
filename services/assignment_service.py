"""Assignments, version history and transfers (plan 1.4 / 1.5, checkpoint 1b).

Ownership decisions read cp_assignments / mp_assignments (effective dated).
The legacy tables (cp_owners, emp_cps, mp_owners, emp_mps) remain the editing
surface of the existing UI; after every mutating request reconcile() makes the
open assignments equal the legacy set: new pairs are opened today, removed
pairs are closed today (valid_to), so history is never lost. /api/health
reports any mismatch.
"""
import datetime
import json

from database import core
from services import audit_service
from services.errors import ApiError


def _today():
    return datetime.date.today().isoformat()


def _legacy_pairs(db, kind):
    return {(r[0], r[1]) for r in db.execute(
        f'SELECT {kind}_id, emp_id FROM {kind}_owners UNION SELECT {kind}_id, emp_id FROM emp_{kind}s')
        if r[0] and r[1]}


def _open_pairs(db, kind):
    return {(r[0], r[1]) for r in db.execute(
        f"SELECT {kind}_id, emp_id FROM {kind}_assignments WHERE responsibility='owner' AND valid_to IS NULL")}


def reconcile(db):
    """Make open owner assignments equal the legacy owner tables. Returns changes."""
    changes = 0
    now = datetime.datetime.now().isoformat(timespec='seconds')
    yesterday = (datetime.date.today() - datetime.timedelta(days=1)).isoformat()
    for kind in ('cp', 'mp'):
        legacy, open_ = _legacy_pairs(db, kind), _open_pairs(db, kind)
        for item, emp in legacy - open_:
            db.execute(f'INSERT INTO {kind}_assignments({kind}_id,emp_id,responsibility,is_primary,valid_from,created_at) '
                       'VALUES(?,?,?,?,?,?)', (item, emp, 'owner', 0, _today(), now))
            changes += 1
        for item, emp in open_ - legacy:
            # closed as of yesterday: from today the pair no longer authorises submissions
            db.execute(f"""UPDATE {kind}_assignments SET valid_to=?, closed_reason='unassigned'
                           WHERE {kind}_id=? AND emp_id=? AND valid_to IS NULL AND responsibility='owner'""",
                       (max(yesterday, '1900-01-01'), item, emp))
            changes += 1
    return changes


def mismatches(db):
    out = {}
    for kind in ('cp', 'mp'):
        legacy, open_ = _legacy_pairs(db, kind), _open_pairs(db, kind)
        if legacy != open_:
            out[kind] = {'only_legacy': len(legacy - open_), 'only_assignments': len(open_ - legacy)}
    return out


def snapshot(db, kind, item_id, user_name, reason='', before=None):
    """Write the next version row for an MP or CP (same transaction as the change).
    `before` (the row prior to an edit) becomes version 1 when no history exists yet."""
    row = db.execute(f'SELECT * FROM {kind}s WHERE id=?', (item_id,)).fetchone()
    if not row:
        return None
    last = db.execute(f'SELECT MAX(version) FROM {kind}_versions WHERE {kind}_id=?', (item_id,)).fetchone()[0] or 0
    if last == 0 and before:
        db.execute(f'INSERT INTO {kind}_versions({kind}_id,version,snapshot,changed_by,changed_at,reason) VALUES(?,?,?,?,?,?)',
                   (item_id, 1, json.dumps(dict(before), default=str), '', datetime.datetime.now().isoformat(timespec='seconds'),
                    'baseline before first recorded edit'))
        last = 1
    snap = dict(row)
    prev = db.execute(f'SELECT snapshot FROM {kind}_versions WHERE {kind}_id=? AND version=?',
                      (item_id, last)).fetchone()
    if prev and json.loads(prev[0]) == json.loads(json.dumps(snap, default=str)):
        return last
    db.execute(f'INSERT INTO {kind}_versions({kind}_id,version,snapshot,changed_by,changed_at,reason) VALUES(?,?,?,?,?,?)',
               (item_id, last + 1, json.dumps(snap, default=str), user_name,
                datetime.datetime.now().isoformat(timespec='seconds'), reason))
    return last + 1


def versions(db, kind, item_id):
    return [dict(r) | {'snapshot': json.loads(r['snapshot'])} for r in db.execute(
        f'SELECT * FROM {kind}_versions WHERE {kind}_id=? ORDER BY version', (item_id,))]


# ── person registry and transfers (1.5) ─────────────────────────────────────

def ensure_person(mdb, dept_code, emp):
    """Return the person id for an employee, creating the registry row if needed."""
    pid = emp['person_id'] if 'person_id' in emp.keys() else None
    if pid:
        return pid
    import random
    import string
    pid = 'P' + ''.join(random.choices(string.ascii_uppercase + string.digits, k=9))
    mdb.execute('INSERT INTO persons(id,emp_code,name,current_dept,current_emp_id,created_at) VALUES(?,?,?,?,?,?)',
                (pid, emp['emp_code'], emp['name'], dept_code, emp['id'],
                 datetime.datetime.now().isoformat(timespec='seconds')))
    return pid


def transfer(src_path, master_path, target_path, source_dept, target_dept, emp_id, effective_date, user):
    """Move an employee to another department in ONE transaction spanning the
    source DB (main), master.db and the target DB. History stays in the source."""
    if source_dept == target_dept:
        raise ApiError('bad_request', 'Target department is the same as the source')
    db = core.connect(src_path, autocommit=True)
    try:
        core.attach(db, master_path, 'master')
        core.attach(db, target_path, 'tgt')
        dept = db.execute('SELECT * FROM master.departments WHERE code=?', (target_dept,)).fetchone()
        if not dept:
            raise ApiError('not_found', f'Department {target_dept} not found')
        if not dept['active']:
            raise ApiError('department_inactive', f'Department {target_dept} is not active')
        emp = db.execute('SELECT * FROM main.employees WHERE id=? AND deleted_at IS NULL', (emp_id,)).fetchone()
        if not emp:
            raise ApiError('emp_not_found', 'Employee not found or already transferred')
        day = (effective_date or _today())[:10]
        with core.immediate(db):
            pid = emp['person_id']
            if not pid:
                existing = db.execute('SELECT id FROM master.persons WHERE current_dept=? AND current_emp_id=?',
                                      (source_dept, emp_id)).fetchone()
                pid = existing['id'] if existing else None
            if not pid:
                import random
                import string
                pid = 'P' + ''.join(random.choices(string.ascii_uppercase + string.digits, k=9))
                db.execute('INSERT INTO master.persons(id,emp_code,name,current_dept,current_emp_id,created_at) '
                           'VALUES(?,?,?,?,?,?)', (pid, emp['emp_code'], emp['name'], source_dept, emp_id,
                                                  datetime.datetime.now().isoformat(timespec='seconds')))
            clash = db.execute('SELECT id FROM tgt.employees WHERE emp_code=? AND deleted_at IS NULL',
                               (emp['emp_code'],)).fetchone()
            if clash:
                raise ApiError('duplicate_emp_code', f"{emp['emp_code']} already exists in {target_dept}")
            import random
            import string
            new_id = ''.join(random.choices(string.ascii_lowercase + string.digits, k=8))
            db.execute('INSERT INTO tgt.employees(id,emp_code,name,role,level,dept,manager_id,email,photo,person_id) '
                       'VALUES(?,?,?,?,?,?,?,?,?,?)',
                       (new_id, emp['emp_code'], emp['name'], emp['role'], emp['level'], emp['dept'], None,
                        emp['email'], emp['photo'], pid))
            closed = 0
            for kind in ('cp', 'mp'):
                cur = db.execute(f"""UPDATE main.{kind}_assignments SET valid_to=?, closed_reason='transferred'
                                     WHERE emp_id=? AND valid_to IS NULL""", (day, emp_id))
                closed += cur.rowcount
                db.execute(f'DELETE FROM main.{kind}_owners WHERE emp_id=?', (emp_id,))
                db.execute(f'DELETE FROM main.emp_{kind}s WHERE emp_id=?', (emp_id,))
            now = datetime.datetime.now().isoformat(timespec='seconds')
            db.execute('UPDATE main.employees SET deleted_at=?, deleted_by=?, transferred_to=?, transferred_at=?, '
                       'person_id=? WHERE id=?', (now, user.get('username', ''), target_dept, day, pid, emp_id))
            db.execute('UPDATE master.persons SET current_dept=?, current_emp_id=? WHERE id=?',
                       (target_dept, new_id, pid))
            db.execute('UPDATE master.users SET employee_id=? , dept_code=? WHERE person_id=?',
                       (new_id, target_dept, pid))
            audit_service.log_audit('EMP_TRANSFER', 'employee', emp_id,
                                    f"{emp['emp_code']} {source_dept} -> {target_dept} effective {day}", conn=db,
                                    dept_code=source_dept, old={'dept': source_dept, 'emp_id': emp_id},
                                    new={'dept': target_dept, 'emp_id': new_id, 'person_id': pid})
            if transfer.fault_after_insert:
                raise RuntimeError('injected transfer failure')
        return {'person_id': pid, 'new_emp_id': new_id, 'closed_assignments': closed, 'effective': day}
    finally:
        db.close()


transfer.fault_after_insert = False  # test seam


def transfer_preview(db, emp_id):
    n = 0
    for kind in ('cp', 'mp'):
        n += db.execute(f'SELECT COUNT(*) FROM {kind}_assignments WHERE emp_id=? AND valid_to IS NULL',
                        (emp_id,)).fetchone()[0]
    perf = db.execute('SELECT COUNT(*) FROM perf WHERE emp_id=?', (emp_id,)).fetchone()[0]
    return {'open_assignments': n, 'perf_rows': perf}
