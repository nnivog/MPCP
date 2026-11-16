"""Monthly results derived from dataset records (MPCP_DATA_MANAGEMENT_PLAN.md C.1, C.7,
C.10 E7, E8, E15, E21; owner decisions OD-DM5 (a), OD-DM13, OD-DM14 of 2026-11-15).

For every (employee, CP, month) a batch touched, the result is recomputed from
the active records of the dataset currently linked to the CP:
  total = records with Status C or NC, compliant = records with Status C,
  status = C when compliant / total >= 95 % (OD-DM5 a), actual_val = that %,
  target_val = 95, unit '%', source = 'dataset:<code>'.
* A key with no counted records gets no row; a derived row that drops to zero
  is removed (OD-DM13; the before-image is kept so Undo restores it).
* A manual result (source manual / import / NULL) is never overwritten: the key
  becomes a conflict for a dataset admin (Keep manual / Replace with derived).
* A change in a reviewed month (older than the dataset's reviewed_month_lag)
  waits for a tick (OD-DM14); until then the key is held in ds_held.
* A key in a locked FY is never written.
This module is one of the guarded perf writers (tests/test_dm4_derivation.py).
"""
import collections
import datetime
import json
import random
import string

from services import calendar_service as cal
from services.errors import ApiError

STATUS_RULE_PCT = 95  # OD-DM5 (a)


def _uid():
    return ''.join(random.choices(string.ascii_lowercase + string.digits, k=8))


def _now():
    return datetime.datetime.now().isoformat(timespec='seconds')


def period_index(pkey):
    fy, m = pkey.split('/M')
    return int(fy[:4]) * 12 + int(m) - 1


def current_index():
    t = cal.today()
    return period_index(cal.period_key(t['fy'], t['bs_month']))


def is_reviewed(pkey, lag):
    """OD-DM14: a month older than `lag` months before the current one."""
    return period_index(pkey) < current_index() - int(lag)


def values(total, compliant):
    pct = round(compliant / total * 100, 2) if total else 0
    nc = total - compliant
    return {'total': total, 'compliant': compliant, 'non_compliant': nc, 'pct_compliant': pct,
            'pct_nc': round(nc / total * 100, 2) if total else 0,
            'status': 'C' if pct >= STATUS_RULE_PCT else 'NC',
            'actual_val': pct, 'target_val': STATUS_RULE_PCT, 'unit': '%'}


def linked(db):
    """cp_id -> (dataset_id, code, reviewed_month_lag) for active current datasets."""
    out = {}
    for r in db.execute('SELECT l.cp_id, d.id, d.code, d.definition_json FROM main.ds_cp_links l '
                        'JOIN main.perf_datasets d ON d.id=l.dataset_id AND d.is_current=1 AND d.active=1'):
        out[r[0]] = (r[1], r[2], json.loads(r[3]).get('reviewed_month_lag', 1))
    return out


def counts(db, keys, links):
    """(emp, cp, period) -> (total, compliant, last event date) from active records
    of the dataset linked to each CP (E15: never another dataset's records)."""
    out = {}
    by_cp = collections.defaultdict(set)
    for emp, cp, pkey in keys:
        by_cp[cp].add(pkey)
    for cp, pkeys in by_cp.items():
        if cp not in links:
            continue
        ds_id = links[cp][0]
        ph = ','.join('?' * len(pkeys))
        for r in db.execute(f"SELECT emp_id, period_key, SUM(status IN ('C','NC')), SUM(status='C'), MAX(event_date) "
                            f"FROM main.ds_records WHERE dataset_id=? AND cp_id=? AND deactivated_at IS NULL "
                            f"AND period_key IN ({ph}) GROUP BY emp_id, period_key", (ds_id, cp, *pkeys)):
            out[(r[0], cp, r[1])] = (r[2] or 0, r[3] or 0, r[4])
    return out


def _conflict_state(db, key):
    r = db.execute('SELECT id, state FROM main.ds_conflicts WHERE emp_id=? AND cp_id=? AND period_key=?',
                   key).fetchone()
    return (r[0], r[1]) if r else (None, None)


def derive(db, keys, *, batch_id=None, ticked_months=(), force_reviewed=False, apply=True, locked=None,
           counts_override=None):
    """Recompute the results of `keys`. Returns a summary; with apply=False it only
    reports what would change (used by the preview's "Effect on results")."""
    links = linked(db)
    if locked is None:
        locked = {r[0] for r in db.execute('SELECT fy FROM main.perf_cache WHERE locked=1')}
    cnt = counts_override if counts_override is not None else counts(db, keys, links)
    res = {'changed': [], 'removed': [], 'conflicts': [], 'held': [], 'locked': [], 'unchanged': 0,
           'c_to_nc': 0, 'nc_to_c': 0, 'months_held': set()}
    fys = set()
    ticked = set(ticked_months)
    for key in sorted(keys, key=lambda k: (k[2], k[1], k[0])):
        emp_id, cp_id, pkey = key
        if cp_id not in links or not pkey:
            continue
        ds_id, code, lag = links[cp_id]
        total, comp, last = cnt.get(key, (0, 0, None))
        fy = pkey.split('/M')[0]
        if fy in locked:
            res['locked'].append(key)
            continue
        ex = db.execute('SELECT * FROM main.perf WHERE emp_id=? AND cp_id=? AND period_key=?', key).fetchone()
        ex = dict(ex) if ex else None
        if ex and not (ex.get('source') or '').startswith('dataset:'):
            cid, state = _conflict_state(db, key)
            if state == 'keep_manual':
                res['held'].append({'key': key, 'reason': 'keep_manual'})
                continue
            if total and state in (None, 'released', 'open'):
                if apply and state != 'open':
                    db.execute('INSERT OR REPLACE INTO main.ds_conflicts(id,cp_id,emp_id,period_key,dataset_id,perf_id,'
                               'state,created_batch,created_at) VALUES(?,?,?,?,?,?,?,?,?)',
                               (cid or _uid(), cp_id, emp_id, pkey, ds_id, ex['id'], 'open', batch_id, _now()))
                res['conflicts'].append(key)
            continue
        new = values(total, comp) if total else None
        old_v = (ex['total'], ex['compliant'], ex['status']) if ex else None
        new_v = (new['total'], new['compliant'], new['status']) if new else None
        if old_v == new_v:
            res['unchanged'] += 1
            if apply:
                db.execute('DELETE FROM main.ds_held WHERE emp_id=? AND cp_id=? AND period_key=?', key)
            continue
        if is_reviewed(pkey, lag) and not force_reviewed and pkey not in ticked:
            res['held'].append({'key': key, 'reason': 'reviewed_month', 'old': old_v, 'new': new_v})
            res['months_held'].add(pkey)
            if apply:
                db.execute('INSERT OR REPLACE INTO main.ds_held(dataset_id,emp_id,cp_id,period_key,since_batch,reason) '
                           'VALUES(?,?,?,?,?,?)', (ds_id, emp_id, cp_id, pkey, batch_id, 'reviewed_month'))
            continue
        if old_v and new_v:
            if old_v[2] == 'C' and new_v[2] == 'NC':
                res['c_to_nc'] += 1
            elif old_v[2] == 'NC' and new_v[2] == 'C':
                res['nc_to_c'] += 1
        if new is None:
            res['removed'].append({'key': key, 'before': ex})
            if apply:
                db.execute('DELETE FROM main.perf WHERE id=?', (ex['id'],))
        else:
            res['changed'].append({'key': key, 'before': ex, 'after': new_v})
            if apply:
                _write(db, key, new, ex, code, last)
        if apply:
            db.execute('DELETE FROM main.ds_held WHERE emp_id=? AND cp_id=? AND period_key=?', key)
            fys.add(fy)
    if apply:
        from services.submission_service import update_cache
        for fy in sorted(fys):
            update_cache(db, fy)
    res['months_held'] = sorted(res['months_held'])
    return res


def _write(db, key, v, ex, code, last_event):
    emp_id, cp_id, pkey = key
    emp = db.execute('SELECT emp_code FROM main.employees WHERE id=?', (emp_id,)).fetchone()
    cp = db.execute('SELECT ref, title, mp_id FROM main.cps WHERE id=?', (cp_id,)).fetchone()
    mp = db.execute('SELECT ref FROM main.mps WHERE id=?', (cp['mp_id'],)).fetchone() if cp['mp_id'] else None
    fy, m = pkey.split('/M')
    month = cal.BS_MONTHS[int(m) - 1]
    pid = ex['id'] if ex else _uid()
    db.execute("""INSERT INTO main.perf(id,fy,bs_month,quarter,emp_id,emp_code,mp_ref,cp_ref,metric,total,compliant,
                    non_compliant,pct_compliant,pct_nc,target_val,actual_val,unit,status,notes,entry_date,cp_id,mp_id,
                    period_key,source)
                  VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                  ON CONFLICT(emp_id, cp_id, period_key) DO UPDATE SET
                    total=excluded.total, compliant=excluded.compliant, non_compliant=excluded.non_compliant,
                    pct_compliant=excluded.pct_compliant, pct_nc=excluded.pct_nc, target_val=excluded.target_val,
                    actual_val=excluded.actual_val, unit=excluded.unit, status=excluded.status,
                    entry_date=excluded.entry_date, source=excluded.source""",
               (pid, fy, month, cal.QUARTER[month], emp_id, emp['emp_code'] if emp else '', mp['ref'] if mp else '',
                cp['ref'], (cp['title'] or cp['ref'] or '')[:60], v['total'], v['compliant'], v['non_compliant'],
                v['pct_compliant'], v['pct_nc'], v['target_val'], v['actual_val'], v['unit'], v['status'], '',
                last_event or '', cp_id, cp['mp_id'] or None, pkey, f'dataset:{code}'))


def reconcile(db, keys):
    """For every derived key that was written: counted records == perf.total (T25)."""
    links = linked(db)
    cnt = counts(db, keys, links)
    for key in keys:
        row = db.execute('SELECT total, source FROM main.perf WHERE emp_id=? AND cp_id=? AND period_key=?',
                         key).fetchone()
        counted = cnt.get(key, (0, 0, None))[0]
        stored = row[0] if row else 0
        if row and not (row[1] or '').startswith('dataset:'):
            continue
        if counted != stored:
            raise ApiError('reconciliation_failed', 'Derived totals disagree with the records; nothing was written',
                           status=500, key='/'.join(key), counted=counted, perf_total=stored)


def keys_from_entries(entries):
    """E7: the union of the old and new (emp, CP, month) keys of every changed record."""
    keys = set()
    for e in entries:
        o = e['outcome']
        if o in ('new', 'updated', 'reactivated') and e.get('emp_id') and e.get('cp_id') and e.get('period_key'):
            keys.add((e['emp_id'], e['cp_id'], e['period_key']))
        ex = e.get('existing')
        if ex and o in ('updated', 'reactivated', 'deactivated') and ex.get('period_key'):
            keys.add((ex['emp_id'], ex['cp_id'], ex['period_key']))
    return keys


def resolve_conflict(db, conflict_id, action, user_name, reason):
    """Keep manual (the manual row stays; derived values held) or Replace with
    derived (the manual row is overwritten; the only write that bypasses the guard)."""
    c = db.execute('SELECT * FROM main.ds_conflicts WHERE id=?', (conflict_id,)).fetchone()
    if not c:
        raise ApiError('not_found', 'Conflict not found', status=404)
    if not reason:
        raise ApiError('reason_required', 'A reason is required')
    key = (c['emp_id'], c['cp_id'], c['period_key'])
    before = db.execute('SELECT * FROM main.perf WHERE emp_id=? AND cp_id=? AND period_key=?', key).fetchone()
    if action == 'keep_manual':
        db.execute("UPDATE main.ds_conflicts SET state='keep_manual', resolved_by=?, resolved_at=?, reason=? WHERE id=?",
                   (user_name, _now(), reason, conflict_id))
        return {'state': 'keep_manual', 'before': dict(before) if before else None}
    if action != 'replace':
        raise ApiError('bad_request', "action must be 'keep_manual' or 'replace'")
    links = linked(db)
    if c['cp_id'] not in links:
        raise ApiError('dataset_inactive', 'The CP is no longer fed by an active dataset', status=409)
    total, comp, last = counts(db, [key], links).get(key, (0, 0, None))
    fy = c['period_key'].split('/M')[0]
    from services.submission_service import assert_writable, update_cache
    assert_writable(db, fy)
    if total:
        _write(db, key, values(total, comp), dict(before) if before else None, links[c['cp_id']][1], last)
    elif before:
        db.execute('DELETE FROM main.perf WHERE id=?', (before['id'],))
    update_cache(db, fy)
    db.execute("UPDATE main.ds_conflicts SET state='replaced', resolved_by=?, resolved_at=?, reason=? WHERE id=?",
               (user_name, _now(), reason, conflict_id))
    return {'state': 'replaced', 'before': dict(before) if before else None}
