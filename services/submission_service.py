"""Race-free performance writes (plan 1.8 / 1.9).

Every perf write path goes through check_write() + _upsert_perf() (write_result()
wraps them in one BEGIN IMMEDIATE; file imports wrap a whole file), so no write bypasses the
UNIQUE(emp_id, cp_id, period_key) key. Checks run in this fixed order:
capability -> user/employee link -> CP (exists, active, not deleted) ->
ownership -> FY lock. The write runs inside BEGIN IMMEDIATE with
INSERT ... ON CONFLICT DO UPDATE.

mode 'add'      accumulate entries into the month (today's intended behaviour,
                now atomic). Status overrides are rejected here.
mode 'replace'  a correction: needs perf.edit, is audited with old and new
                values in the same transaction. Explicit C/NC/NA overrides are
                accepted only here, stored as given.
mode 'skip'     import_perf semantics: an existing key is skipped, never
                overwritten.

Phase 2c: the status is scoring_service's, from the CP's own definition
(policy 3.1) — direction, target_val, bounds and tolerance_pct. The guessed
direction, the fixed +/-5 % and the digit-scraping target parser are deleted,
and so is the separate >= 95 % rule an accumulated row used, which was a second
status rule for the same CP. A CP whose tolerance is unset stores
status = 'PENDING_POLICY' and no figure: the result is submitted and counts as
submitted, and only the rule is missing (policy 3.2).
"""
import datetime
import hashlib
import json
import random
import string

from database import core
from services import audit_service, calendar_service as cal, permission_service as perm
from services import scoring_service as sc
from services import workflow_service as wf
from services.errors import ApiError


def uid():
    return ''.join(random.choices(string.ascii_lowercase + string.digits, k=8))


# ── FY lock (1.8) ───────────────────────────────────────────────────────────

def lock_state(db, fy):
    r = db.execute('SELECT locked, locked_by, locked_at, lock_reason FROM main.perf_cache WHERE fy=?',
                   (fy,)).fetchone()
    return dict(r) if r else None


def assert_writable(db, fy, user=None):
    st = lock_state(db, fy)
    if st and st['locked']:
        who = st.get('locked_by') or 'an administrator'
        why = st.get('lock_reason') or 'no reason recorded'
        raise ApiError('fy_locked', f'FY {fy} is locked by {who}: {why}', fy=fy,
                       locked_by=st.get('locked_by'), locked_at=st.get('locked_at'), reason=st.get('lock_reason'))


def update_cache(db, fy):
    cnt = db.execute('SELECT COUNT(*) FROM main.perf WHERE fy=?', (fy,)).fetchone()[0]
    now = datetime.datetime.now().isoformat()
    db.execute('INSERT OR IGNORE INTO main.perf_cache(fy,label,record_count,created_at,updated_at,locked) '
               'VALUES(?,?,?,?,?,?)', (fy, f'FY {fy}', cnt, now, now, 0))
    db.execute('UPDATE main.perf_cache SET record_count=?, updated_at=? WHERE fy=?', (cnt, now, fy))


# ── lookups ─────────────────────────────────────────────────────────────────

def find_employee(db, emp_id=None, emp_code=None):
    if emp_id:
        r = db.execute('SELECT * FROM main.employees WHERE id=?', (emp_id,)).fetchone()
    elif emp_code:
        r = db.execute('SELECT * FROM main.employees WHERE emp_code=? AND deleted_at IS NULL',
                       (str(emp_code).strip(),)).fetchone()
    else:
        r = None
    return r


def find_cp(db, cp_id=None, cp_ref=None):
    if cp_id:
        return db.execute('SELECT * FROM main.cps WHERE id=?', (cp_id,)).fetchone()
    if cp_ref:
        r = db.execute('SELECT * FROM main.cps WHERE ref=? AND deleted_at IS NULL', (cp_ref,)).fetchone()
        return r or db.execute('SELECT * FROM main.cps WHERE ref=? ORDER BY deleted_at DESC LIMIT 1',
                               (cp_ref,)).fetchone()
    return None


def is_owner(db, emp_id, cp_id, on_date=None):
    """1b: effective-dated cp_assignments decide ownership."""
    day = (on_date or datetime.date.today().isoformat())[:10]
    r = db.execute("""SELECT 1 FROM main.cp_assignments WHERE cp_id=? AND emp_id=? AND responsibility='owner'
                      AND valid_from<=? AND (valid_to IS NULL OR valid_to>=?) LIMIT 1""",
                   (cp_id, emp_id, day, day)).fetchone()
    return r is not None


def _sha(body):
    return hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()


# ── the single write path ───────────────────────────────────────────────────

def dataset_feeding(db, cp_id):
    """Code of the active dataset that feeds this CP, or None (ds_cp_links, E19)."""
    try:
        r = db.execute('SELECT d.code FROM main.ds_cp_links l JOIN main.perf_datasets d '
                       'ON d.id=l.dataset_id AND d.is_current=1 AND d.active=1 WHERE l.cp_id=?', (cp_id,)).fetchone()
    except Exception:  # a department not migrated to m0006 yet has no datasets
        return None
    return r[0] if r else None


def assert_not_dataset_fed(db, cp_id=None, row=None):
    """One guard for dataset-fed CPs (C.7, OD-DM7): no manual write to a CP fed by
    an active dataset, and no edit or delete of a derived row. Derivation and
    'Replace with derived' are the only writers that skip it."""
    cp_id = cp_id or (row['cp_id'] if row is not None else None)
    code = dataset_feeding(db, cp_id) if cp_id else None
    src = (row['source'] if row is not None and 'source' in row.keys() else None) or ''
    if code or (src.startswith('dataset:') and dataset_feeding(db, cp_id)):
        name = code or src.split(':', 1)[1]
        raise ApiError('dataset_fed_cp', f'This CP is filled from dataset {name}; correct the source report and '
                       f'refresh, or deactivate dataset {name}', status=409, dataset=name)


def check_write(db, user, *, emp_id=None, emp_code=None, cp_id=None, cp_ref=None, date=None, fy=None,
                bs_month=None, total=0, compliant=0, actual_val=0, unit=None, metric=None,
                status_override=None, mode='add', source='manual', draft=False):
    """Every check of a performance write, in the fixed order: capability ->
    user/employee link -> CP -> ownership -> FY lock -> values. Writes nothing.
    Returns the prepared write for _upsert_perf. Raises ApiError on the first failure.
    Used by write_result() and by the file imports (one transaction per file)."""
    caps = perm.caps_for(user.get('role'))
    # 1. capability
    if not ({'perf.submit.own', 'perf.submit.any'} & caps):
        raise ApiError('forbidden_capability', 'Requires perf.submit.own (staff)', capability='perf.submit.own')
    if mode == 'replace' and 'perf.edit' not in caps:
        raise ApiError('forbidden_capability', 'Correcting a total requires perf.edit (dept_admin); '
                       'ask your department admin', capability='perf.edit', granted_by='dept_admin')
    any_emp = 'perf.submit.any' in caps
    override = (status_override or '').strip().upper()
    if override and override not in ('C', 'NC', 'NA'):
        raise ApiError('bad_request', f"Status override must be C, NC or NA, got '{status_override}'")
    if override and mode != 'replace':
        raise ApiError('override_requires_replace',
                       'A C/NC/NA override can only be set through "Correct total (replace)"')

    # 2. employee and user link
    emp = find_employee(db, emp_id, emp_code)
    if not any_emp:
        own = user.get('employee_id')
        if not own:
            raise ApiError('not_linked', 'Your account is not linked to an employee record; '
                           'contact your department admin')
        if not emp or emp['id'] != own:
            raise ApiError('not_owner', 'You can only enter results for yourself')
    if not emp:
        raise ApiError('emp_not_found', f'Employee not found: {emp_code or emp_id}', emp_code=emp_code)
    if emp['deleted_at']:
        raise ApiError('emp_not_found', f"Employee {emp['emp_code']} is deleted")

    # 3. CP
    cp = find_cp(db, cp_id, cp_ref)
    if not cp:
        raise ApiError('cp_not_found', f'CP not found: {cp_ref or cp_id}', cp_ref=cp_ref)
    if cp['deleted_at']:
        raise ApiError('cp_deleted', f"CP {cp['ref']} is deleted", cp_ref=cp['ref'])
    if (cp['status'] or 'active') != 'active':
        raise ApiError('cp_closed', f"CP {cp['ref']} is closed", cp_ref=cp['ref'])
    assert_not_dataset_fed(db, cp['id'])

    fy, month, entry_date = cal.resolve_period(date, fy, bs_month)

    # 4. ownership
    if not any_emp and not is_owner(db, emp['id'], cp['id'], entry_date or None):
        raise ApiError('not_owner', f"You are not an owner of CP {cp['ref']}", cp_ref=cp['ref'])

    # 5. FY lock (checked again inside the transaction by _upsert_perf)
    assert_writable(db, fy, user)

    # 6. values
    total = int(float(total or 0))
    compliant = int(float(compliant or 0))
    if total < 0 or compliant < 0:
        raise ApiError('bad_request', 'Counts cannot be negative')
    if not override and total <= 0:
        raise ApiError('bad_request', 'Total must be greater than 0')
    if compliant > total:
        raise ApiError('bad_request', f'Compliant ({compliant}) cannot exceed total ({total})')
    # The CP defines the measure (policy 3.1): its structured unit wins over
    # whatever a caller or an import column says, and the free-text cps.target is
    # kept for reference and never parsed again (D11).
    unit = (cp['unit'] or unit or '')[:20]
    # D1: an omitted actual is absent, not a measured zero. score_row returns
    # PENDING_POLICY with reason 'no_actual' for it; storing 0.0 claimed the
    # employee achieved nothing, which is a different statement from silence.
    if actual_val in (None, ''):
        actual_val = None
    else:
        try:
            actual_val = float(actual_val)
        except (TypeError, ValueError):
            raise ApiError('bad_request', f"Actual value must be a number, got '{actual_val}'")
    metric = (metric or (cp['title'] or cp['ref'] or ''))[:60]
    mp_ref, mp_id = '', cp['mp_id'] or None
    if cp['mp_id']:
        mp = db.execute('SELECT ref FROM main.mps WHERE id=?', (cp['mp_id'],)).fetchone()
        mp_ref = mp['ref'] if mp else ''
    return {'user': user, 'emp': emp, 'cp': cp, 'fy': fy, 'month': month, 'entry_date': entry_date,
            'pkey': cal.period_key(fy, month), 'total': total, 'compliant': compliant, 'actual_val': actual_val,
            'unit': unit, 'metric': metric, 'tgt_val': cp['target_val'], 'mp_ref': mp_ref, 'mp_id': mp_id,
            'override': override, 'mode': mode, 'source': source, 'draft': bool(draft)}


def _upsert_perf(db, w, notes=''):
    """Write one prepared result (from check_write). Transaction-free: the caller
    holds the transaction and calls update_cache() once per touched FY.
    Returns (result, old_row_dict_or_None); result has 'skipped' for mode 'skip'
    on an existing key."""
    emp, cp, fy, month, pkey, mode = w['emp'], w['cp'], w['fy'], w['month'], w['pkey'], w['mode']
    override, entry_date = w['override'], w['entry_date']
    total, compliant, actual_val = w['total'], w['compliant'], w['actual_val']
    assert_writable(db, fy, w['user'])
    existing = db.execute('SELECT * FROM main.perf WHERE emp_id=? AND cp_id=? AND period_key=?',
                          (emp['id'], cp['id'], pkey)).fetchone()
    if existing and mode == 'skip':
        return {'skipped': True, 'id': existing['id'], 'period_key': pkey, 'reason': 'exists'}, dict(existing)
    old = dict(existing) if existing else None
    if override == 'NA':
        compliant, nc = 0, 0
    elif override == 'C':
        compliant, nc = total, 0
    elif override == 'NC':
        compliant, nc = 0, total
    else:
        nc = total - compliant
    accumulated = False
    stamp = (entry_date or datetime.date.today().isoformat())
    if existing and mode == 'add':
        accumulated = True
        total = (existing['total'] or 0) + total
        compliant = (existing['compliant'] or 0) + compliant
        nc = total - compliant
        # OD-S9 (open): nobody chose `max`. For a CP filed daily it means one good
        # day sets the month. The counts accumulate correctly; only the actual is
        # unresolved, so this keeps what the code has always done.
        actuals = [v for v in (actual_val, existing['actual_val']) if v is not None]
        actual_val = max(actuals) if actuals else None
        note_txt = existing['notes'] or ''
        if notes:
            note_txt = (note_txt + '\n' if note_txt else '') + f'[{stamp}] {notes}'
    else:
        note_txt = notes or ''
    # pct_compliant / pct_nc are this one record's own share of what was counted.
    # They are not a figure for the CP, the month or anybody: the figure is the
    # score below, and totalling these was the volume formula the gate rejected.
    pct_c = round(compliant / total * 100, 2) if total else 0
    pct_nc = round(nc / total * 100, 2) if total else 0
    # One status rule, from the CP's own definition (policy 3.1/3.2). An
    # accumulated row used to get its own >= 95 % record-share rule here, so the
    # same CP was judged two different ways depending on how often it was filed.
    scored = sc.score_row(actual_val, {k: cp[k] for k in sc.CP_FIELDS})
    # OD-S8: which of the two set the status is recorded, so a rescore can keep a
    # person's decision and rewrite only what the old formula left behind. An
    # existing override survives a later 'add' that carries no override of its own.
    status_override = override or (existing['status_override'] if existing else None)
    status = status_override or scored['status']
    # Any write resets the lifecycle: the number changed, so a prior sign-off is
    # stale, and an amendment to an approved result starts a new cycle (OD-W4 a).
    # Writing is submitting, because OD-W3 (b) scores a submitted result at once;
    # a caller that is not finished asks for a draft explicitly.
    wf_state = wf.DRAFT if w.get('draft') else wf.DEFAULT_STATE
    pid = existing['id'] if existing else uid()
    db.execute("""INSERT INTO main.perf(id,fy,bs_month,quarter,emp_id,emp_code,mp_ref,cp_ref,metric,total,
                    compliant,non_compliant,pct_compliant,pct_nc,target_val,actual_val,unit,status,notes,
                    entry_date,cp_id,mp_id,period_key,source,achievement_pct,score_pct,status_override,
                    wf_state,wf_actor,wf_at,wf_reason)
                  VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                  ON CONFLICT(emp_id, cp_id, period_key) DO UPDATE SET
                    total=excluded.total, compliant=excluded.compliant, non_compliant=excluded.non_compliant,
                    pct_compliant=excluded.pct_compliant, pct_nc=excluded.pct_nc,
                    target_val=excluded.target_val, actual_val=excluded.actual_val, unit=excluded.unit,
                    status=excluded.status, notes=excluded.notes, metric=excluded.metric,
                    entry_date=excluded.entry_date, emp_code=excluded.emp_code,
                    mp_ref=excluded.mp_ref, cp_ref=excluded.cp_ref, mp_id=excluded.mp_id, source=excluded.source,
                    achievement_pct=excluded.achievement_pct, score_pct=excluded.score_pct,
                    status_override=excluded.status_override, wf_state=excluded.wf_state,
                    wf_actor=excluded.wf_actor, wf_at=excluded.wf_at, wf_reason=excluded.wf_reason""",
               (pid, fy, month, cal.QUARTER[month], emp['id'], emp['emp_code'] or '', w['mp_ref'], cp['ref'],
                w['metric'], total, compliant, nc, pct_c, pct_nc, w['tgt_val'], actual_val, w['unit'], status,
                note_txt, entry_date or (existing['entry_date'] if existing else ''), cp['id'], w['mp_id'], pkey,
                w.get('source', 'manual'), scored['achievement_pct'], scored['score_pct'],
                status_override, wf_state, (w['user'] or {}).get('username', ''), stamp, ''))
    result = {'id': pid, 'fy': fy, 'bs_month': month, 'quarter': cal.QUARTER[month], 'period_key': pkey,
              'emp_code': emp['emp_code'], 'emp_id': emp['id'], 'mp_ref': w['mp_ref'], 'cp_ref': cp['ref'],
              'metric': w['metric'], 'total': total, 'compliant': compliant, 'non_compliant': nc,
              'pct_compliant': pct_c, 'pct_nc': pct_nc, 'status': status, 'unit': w['unit'],
              'achievement_pct': scored['achievement_pct'], 'score_pct': scored['score_pct'],
              'status_override': status_override, 'wf_state': wf_state,
              'not_scored': scored['reason'] if scored['score_pct'] is None else None,
              'notes': note_txt, 'loc': '', 'accumulated': accumulated, 'mode': mode,
              'previous_total': old['total'] if old else 0, 'replaced': bool(old) and mode == 'replace'}
    return result, old


def write_result(db, user, *, emp_id=None, emp_code=None, cp_id=None, cp_ref=None, date=None, fy=None,
                 bs_month=None, total=0, compliant=0, actual_val=0, unit=None, notes='',
                 status_override=None, mode='add', metric=None, reason='', idem_key=None, idem_body=None,
                 master_path=None, source='api', draft=False):
    w = check_write(db, user, emp_id=emp_id, emp_code=emp_code, cp_id=cp_id, cp_ref=cp_ref, date=date, fy=fy,
                    bs_month=bs_month, total=total, compliant=compliant, actual_val=actual_val, unit=unit,
                    metric=metric, status_override=status_override, mode=mode, draft=draft)
    atomic_audit = mode == 'replace'
    if atomic_audit and master_path:
        core.attach(db, master_path, 'master')
    body_sha = _sha(idem_body) if idem_key else None

    with core.immediate(db):
        if idem_key:
            prev = db.execute('SELECT body_sha256, response_json FROM main.idempotency_keys WHERE user_id=? AND key=?',
                              (user.get('id', ''), idem_key)).fetchone()
            if prev:
                if prev['body_sha256'] != body_sha:
                    raise ApiError('idempotency_key_reused', 'This request key was already used with different data',
                                   key=idem_key)
                out = json.loads(prev['response_json'])
                out['replayed'] = True
                return out
        result, old = _upsert_perf(db, w, notes)
        if result.get('skipped'):
            return result
        update_cache(db, w['fy'])
        if atomic_audit:
            audit_service.log_audit('PERF_REPLACE', 'perf', result['id'],
                                    f'Correction for {w["cp"]["ref"]} {w["pkey"]}', conn=db,
                                    old=old, new=result, reason=reason)
        if idem_key:
            db.execute('INSERT INTO main.idempotency_keys(user_id,key,body_sha256,response_json,created_at) '
                       'VALUES(?,?,?,?,?)', (user.get('id', ''), idem_key, body_sha, json.dumps(result),
                                             datetime.datetime.now().isoformat()))
    return result


def purge_idempotency(db, hours=24):
    cutoff = (datetime.datetime.now() - datetime.timedelta(hours=hours)).isoformat()
    db.execute('DELETE FROM idempotency_keys WHERE created_at < ?', (cutoff,))
