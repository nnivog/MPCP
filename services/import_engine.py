"""Import engine: the batch lifecycle (MPCP_DATA_MANAGEMENT_PLAN.md C.6, C.9, C.10 E1-E6, E16).

The engine owns import_batches / import_batch_rows: limits, reading, status, TTL,
the cross-process "committing" marker, the stale-preview check, the commit
transaction, reconciliation, audit and undo bookkeeping. What a row means and
which tables it writes belong to the kind adapter (dataset_service for
'dataset/<code>' batches; the master kinds arrive with DM-1).

Status enum (C.9): previewed, awaiting_review, committing, committed, failed,
expired, rolled_back. Row outcomes (F.7.13) plus internal flag_cleared.

Flow:
  preview(db, ...)   read + check + classify, store the mapped CSV and the
                     outcomes; nothing in the dataset tables changes.
  commit(db, ...)    compare-and-set to 'committing' (short transaction),
                     re-read the stored CSV and re-classify BEFORE the write
                     transaction (E1), compare the outcome digest and basis
                     (E6), then one BEGIN IMMEDIATE with a large page cache:
                     adapter writes, batch rows, reconciliation, audit last (E2).
  undo(db, ...)      adapter undo plus status rolled_back, one transaction.
"""
import csv
import datetime
import hashlib
import json
import os
import shutil
import socket
import threading
import uuid

from database import core
from services import audit_service
from services import dataset_service as DS
from services import derivation as DV
from services import dataset_rules as R
from services.errors import ApiError
from services.import_readers import ReadError, limits, open_rows, read_report_range

COMMITTABLE = ('previewed', 'awaiting_review')
PAGE_MAX = 500
_parse_slots = threading.BoundedSemaphore(max(1, int(os.environ.get('MPCP_IMPORT_PARSE_SLOTS', '2') or 2)))


def _env_int(name, default):
    try:
        return int(os.environ.get(name, '') or default)
    except ValueError:
        return default


def _now():
    return datetime.datetime.now()


def _iso(dt):
    return dt.isoformat(timespec='seconds')


def batch_dir(data_dir, batch_id):
    return os.path.join(data_dir, 'imports', batch_id)


# ── the cross-process "import running" marker (E3) ─────────────────────────

def _pid_alive(pid):
    if not pid:
        return False
    try:
        if os.name == 'nt':
            import ctypes
            h = ctypes.windll.kernel32.OpenProcess(0x1000, False, int(pid))  # QUERY_LIMITED_INFORMATION
            if not h:
                return False
            code = ctypes.c_ulong()
            ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(code))
            ctypes.windll.kernel32.CloseHandle(h)
            return code.value == 259  # STILL_ACTIVE
        os.kill(int(pid), 0)
        return True
    except (OSError, ValueError, AttributeError):
        return False


def recover_stale(db):
    """Mark 'committing' batches whose process is gone or that are older than
    MPCP_COMMIT_STALE_MINUTES as failed (commit_interrupted). A rolled-back
    transaction wrote nothing, so this is safe. Returns the ids recovered."""
    stale_min = _env_int('MPCP_COMMIT_STALE_MINUTES', 15)
    cutoff = _now() - datetime.timedelta(minutes=stale_min)
    host = socket.gethostname()
    out = []
    for b in db.execute("SELECT id, committing_pid, committing_host, committing_started_at FROM main.import_batches "
                        "WHERE status='committing'").fetchall():
        gone = b['committing_host'] == host and not _pid_alive(b['committing_pid'])
        try:
            started = datetime.datetime.fromisoformat(b['committing_started_at'] or '')
        except ValueError:
            started = None
        if gone or started is None or started < cutoff:
            db.execute("UPDATE main.import_batches SET status='failed', error=? WHERE id=? AND status='committing'",
                       ('commit_interrupted', b['id']))
            out.append(b['id'])
    if out:
        db.commit()
    return out


def running(db):
    """The batch currently committing in this department, or None (one indexed read)."""
    try:
        row = db.execute("SELECT id, created_by, committing_started_at, committing_pid, committing_host "
                         "FROM main.import_batches WHERE status='committing' LIMIT 1").fetchone()
    except Exception:  # department not migrated yet
        return None
    if row and recover_stale(db):
        return running(db)
    return dict(row) if row else None


def import_running_error(row):
    return ApiError('import_running', f"Import running (started by {row['created_by']} at "
                    f"{(row['committing_started_at'] or '')[11:16]}); try again when it finishes",
                    status=409, batch=row['id'], started_by=row['created_by'],
                    started_at=row['committing_started_at'], retry_after=30)


# ── reading ────────────────────────────────────────────────────────────────

def _read(path, defn, sheet=None, table=None, manual_window=None, refs=None):
    """Read a file through the hardened reader and check every row (E22: at most
    MPCP_IMPORT_PARSE_SLOTS parses at once)."""
    if not _parse_slots.acquire(timeout=300):
        raise ApiError('busy', 'Too many imports are being read; try again in a minute', status=503)
    try:
        try:
            rows = open_rows(path, sheet=sheet, table=table)
        except ReadError as e:
            raise ApiError(e.code, e.message, status=413 if e.code == 'file_too_large' else 400,
                           fix=e.fix, **e.details)
        chk = DS.Checker(rows.header, defn, refs)
        if chk.missing:
            for _ in rows.rows:
                pass
            raise ApiError('structure_changed', f"Missing standard columns: {', '.join(chk.missing)}",
                           status=422, missing=chk.missing, found=rows.header,
                           fix='add the missing C.0 columns in Power Query (docs/powerquery/)')
        checked = [chk.row(n, v) for n, v in rows.rows]
        rr = None
        if not chk.windows and not (manual_window and manual_window[0]):
            rr = read_report_range(path)
        window = chk.window(manual_window, rr)
        return chk, checked, window, rows.info
    finally:
        _parse_slots.release()


def _write_mapped_csv(path, checked, keep):
    cols = DS.OUT_COLS + list(keep)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', newline='', encoding='utf-8') as f:
        w = csv.writer(f)
        w.writerow(['_row_no'] + cols)
        for c in checked:
            w.writerow([c['row_no']] + [c['values'].get(k, '') for k in cols])


def _read_mapped_csv(path, defn, refs):
    """Re-check the stored mapped rows (same Checker, same canonical values)."""
    with open(path, newline='', encoding='utf-8') as f:
        rd = csv.reader(f)
        header = next(rd)
        chk = DS.Checker(header[1:], defn, refs)
        checked = [chk.row(int(r[0]), r[1:]) for r in rd]
    return chk, checked


# ── batches ────────────────────────────────────────────────────────────────

def _kind(defn):
    return f"dataset/{defn['code']}"


def _basis(defn, refs):
    return {'definition_version': defn['version'], 'cps': sorted(defn['cps']),
            'refs': refs.basis([refs.cps[c][0] for c in defn['cps'] if c in refs.cps])}


def _months_ticked(db, batch_id):
    return {r[0] for r in db.execute("SELECT record_key FROM main.import_decisions WHERE batch_id=? "
                                     "AND kind='reviewed_month' AND value_json='true'", (batch_id,))}


def _effect(db, existing, entries, ticked):
    """F.7.2 Effect on results, simulated in memory (nothing is written)."""
    keys = DV.keys_from_entries(entries)
    sim = DS.simulate_counts(existing, entries, keys)
    r = DV.derive(db, keys, apply=False, counts_override=sim, ticked_months=ticked)
    return {'changes': len(r['changed']) + len(r['removed']), 'removed': len(r['removed']),
            'c_to_nc': r['c_to_nc'], 'nc_to_c': r['nc_to_c'], 'conflicts': len(r['conflicts']),
            'held': len(r['held']), 'months_held': r['months_held'], 'locked': len(r['locked'])}


def _decisions(db, batch_id):
    return {r['record_key']: json.loads(r['value_json'] or 'true') for r in db.execute(
        "SELECT record_key, value_json FROM main.import_decisions WHERE batch_id=? AND kind='reactivate'",
        (batch_id,))}


def _store_preview_rows(db, batch_id, entries):
    db.execute('DELETE FROM main.import_batch_rows WHERE batch_id=?', (batch_id,))
    for e in entries:
        if e['outcome'] == 'unchanged':
            continue
        after = None
        if e['outcome'] in ('new', 'updated', 'reactivated', 'skipped'):
            after = json.dumps(e['values'], ensure_ascii=False)
        before = None
        if e.get('existing') and e['outcome'] in ('updated', 'reactivated', 'skipped'):
            before = e['existing']['data_json']
        db.execute('INSERT INTO main.import_batch_rows(batch_id,row_no,entity,record_key,outcome,reason,before_json,'
                   'after_json) VALUES(?,?,?,?,?,?,?,?)',
                   (batch_id, e.get('row_no'), e.get('entity', 'file_row'), e.get('key'), e['outcome'],
                    e.get('reason', ''), before, after))


def _counts(chk_summary, counts, entries):
    c = {k: counts.get(k, 0) for k in ('new', 'updated', 'unchanged', 'reactivated', 'skipped', 'rejected',
                                       'duplicate', 'missing', 'deactivated')}
    c['file_rows'] = chk_summary['rows']
    c['needs_decision'] = sum(1 for e in entries if e.get('needs_decision') and e['outcome'] == 'skipped')
    c['review'] = [f['code'] for f in chk_summary.get('file_findings', []) if f.get('severity') == 'review']
    return c


def preview(db, cfg, user, dataset_id, upload_path, file_name, mode='upsert', sheet=None, table=None,
            manual_window=None, batch_id=None):
    """Read, check and classify a file; store the mapped CSV and the outcomes.
    Writes only import_batches / import_batch_rows. Returns the preview dict."""
    if mode not in ('upsert', 'insert_only', 'full_replace'):
        raise ApiError('bad_request', "mode must be 'upsert', 'insert_only' or 'full_replace'")
    defn = DS.runtime_definition(db, dataset_id)
    refs = DS.Refs(db)
    with open(upload_path, 'rb') as f:
        sha = hashlib.sha256(f.read()).hexdigest()
    size = os.path.getsize(upload_path)
    chk, checked, window, info = _read(upload_path, defn, sheet, table, manual_window, refs)
    if defn['window'] == 'manual' and not window:
        raise ApiError('window_required', 'Enter the coverage window (from / to) for this file', status=422)
    summary = chk.summary(window)
    drop = _drop_finding(db, defn['id'], window, summary['rows']) if mode != 'full_replace' else None
    if drop:
        summary['file_findings'].append(drop)
    batch_id = batch_id or ('b' + uuid.uuid4().hex[:15])
    stored = os.path.join(batch_dir(cfg.DATA_DIR, batch_id), 'source.mapped.csv')
    _write_mapped_csv(stored, checked, defn['keep'])
    return _classify_and_store(db, cfg, user, defn, refs, batch_id, chk, checked, window, summary, mode,
                               stored, file_name, sha, size, info, new=True)


def _drop_finding(db, dataset_id, window, rows):
    """C.10 E13: a file with many fewer rows than the last committed batch for the
    same coverage window is held for review (an empty or cut-off export)."""
    if not window:
        return None
    prev = db.execute("SELECT id, counts_json FROM main.import_batches WHERE dataset_id=? AND status='committed' "
                      "AND coverage_from=? AND coverage_to=? ORDER BY committed_at DESC LIMIT 1",
                      (dataset_id, window[0].isoformat(), window[1].isoformat())).fetchone()
    if not prev:
        return None
    before = json.loads(prev['counts_json'] or '{}').get('file_rows', 0)
    pct = _env_int('MPCP_DROP_REVIEW_PCT', 20)
    if before and rows < before * (100 - pct) / 100:
        return {'code': 'row_drop', 'severity': 'review', 'previous_batch': prev['id'], 'previous_rows': before,
                'rows': rows, 'detail': f'{rows} rows against {before} in the last import of the same window',
                'fix': 'check the export is complete; a dataset admin can accept the drop'}
    return None


def _classify_and_store(db, cfg, user, defn, refs, batch_id, chk, checked, window, summary, mode, stored,
                        file_name, sha, size, info, new):
    existing = DS.existing_map(db, defn['id'])
    decisions = {} if new else _decisions(db, batch_id)
    entries, counts = DS.classify(checked, chk.duplicates(), existing, mode, window, decisions, refs.locked)
    summary['effect'] = _effect(db, existing, entries, set() if new else _months_ticked(db, batch_id))
    dig = DS.digest(entries)
    basis = _basis(defn, refs)
    counts_d = _counts(summary, counts, entries)
    ttl = _env_int('MPCP_PREVIEW_TTL_HOURS', 24)
    now = _now()
    with core.immediate(db):
        if new:
            db.execute('INSERT INTO main.import_batches(id,kind,dataset_id,dataset_version,file_name,file_sha256,'
                       'file_size,stored_path,mode,coverage_from,coverage_to,status,counts_json,created_by,'
                       'created_at,expires_at,basis_json,outcome_digest,result_json) '
                       'VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                       (batch_id, _kind(defn), defn['id'], defn['version'], file_name, sha, size, stored, mode,
                        window[0].isoformat() if window else None, window[1].isoformat() if window else None,
                        'previewed', json.dumps(counts_d), user.get('username', ''), _iso(now),
                        _iso(now + datetime.timedelta(hours=ttl)), json.dumps(basis), dig,
                        json.dumps({'summary': summary, 'file': info})))
        else:
            db.execute('UPDATE main.import_batches SET mode=?, counts_json=?, basis_json=?, outcome_digest=?, '
                       'result_json=? WHERE id=?',
                       (mode, json.dumps(counts_d), json.dumps(basis), dig,
                        json.dumps({'summary': summary, 'file': info}), batch_id))
        _store_preview_rows(db, batch_id, entries)
    return get_batch(db, batch_id)


def repreview(db, cfg, user, batch_id, mode):
    """Re-run the preview of the same stored rows, e.g. after a mode change (F.7.1).
    Decisions already taken are kept (F.7.6)."""
    b = _batch_row(db, batch_id)
    if b['status'] not in COMMITTABLE:
        raise ApiError('batch_not_committable', f"Batch is {b['status']}", status=409, status_now=b['status'])
    defn = DS.runtime_definition(db, b['dataset_id'])
    refs = DS.Refs(db)
    chk, checked = _read_mapped_csv(b['stored_path'], defn, refs)
    window = _window_of(b)
    summary = chk.summary(window)
    drop = _drop_finding(db, defn['id'], window, summary['rows']) if (mode or b['mode']) != 'full_replace' else None
    if drop:
        summary['file_findings'].append(drop)
    old = json.loads(b['result_json'] or '{}')
    return _classify_and_store(db, cfg, user, defn, refs, batch_id, chk, checked, window, summary, mode or b['mode'],
                               b['stored_path'], b['file_name'], b['file_sha256'], b['file_size'],
                               old.get('file', {}), new=False)


def _window_of(b):
    if b['coverage_from'] and b['coverage_to']:
        return (datetime.date.fromisoformat(b['coverage_from']), datetime.date.fromisoformat(b['coverage_to']))
    return None


def _batch_row(db, batch_id):
    b = db.execute('SELECT * FROM main.import_batches WHERE id=?', (batch_id,)).fetchone()
    if not b:
        raise ApiError('not_found', f'Import batch {batch_id} not found', status=404)
    return b


def expire(db, cfg):
    """previewed batches past their TTL become expired and lose their mapped CSV
    (their row outcomes stay); awaiting_review pauses expiry up to 7 days (F.7.3)."""
    now = _iso(_now())
    rows = db.execute("SELECT id, stored_path FROM main.import_batches WHERE status IN ('previewed','awaiting_review') "
                      "AND expires_at < ?", (now,)).fetchall()
    for r in rows:
        db.execute("UPDATE main.import_batches SET status='expired' WHERE id=?", (r['id'],))
        _drop_csv(r['stored_path'])
    if rows:
        db.commit()
    return len(rows)


def _drop_csv(path):
    if path and os.path.exists(path):
        try:
            shutil.rmtree(os.path.dirname(path), ignore_errors=True)
        except OSError:
            pass


def get_batch(db, batch_id, page=1, per_page=100, outcome=None, q=None):
    b = dict(_batch_row(db, batch_id))
    per_page = max(1, min(int(per_page or 100), PAGE_MAX))
    page = max(1, int(page or 1))
    where, args = ['batch_id=?'], [batch_id]
    if outcome:
        where.append('outcome=?')
        args.append(outcome)
    if q:
        where.append('record_key LIKE ?')
        args.append(f'%{q}%')
    total = db.execute(f"SELECT COUNT(*) FROM main.import_batch_rows WHERE {' AND '.join(where)}", args).fetchone()[0]
    rows = [dict(r) for r in db.execute(
        f"SELECT row_no, entity, record_key, outcome, reason, before_json, after_json FROM main.import_batch_rows "
        f"WHERE {' AND '.join(where)} ORDER BY COALESCE(row_no, 999999999), id LIMIT ? OFFSET ?",
        args + [per_page, (page - 1) * per_page])]
    result = json.loads(b.pop('result_json') or '{}')
    b['counts'] = json.loads(b.pop('counts_json') or '{}')
    b.pop('basis_json', None)
    b['summary'] = result.get('summary', {})
    b['file'] = result.get('file', {})
    b['commit_result'] = result.get('commit')
    b['decisions'] = _decisions(db, batch_id)
    b['accept_drop'] = db.execute("SELECT 1 FROM main.import_decisions WHERE batch_id=? AND kind='accept_drop' "
                                  "AND value_json='true'", (batch_id,)).fetchone() is not None
    b['rows'] = rows
    b['page'] = {'page': page, 'per_page': per_page, 'total': total}
    b['blocks'] = _blocks(b)
    return b


def _blocks(b):
    out = []
    c = b['counts']
    if c.get('duplicate'):
        out.append({'code': 'duplicate_key_in_file', 'detail': f"{c['duplicate']} rows share a key with another row"})
    for f in b['summary'].get('file_findings', []):
        if f.get('severity') not in ('warning', 'review'):
            out.append({'code': f['code'], 'detail': f.get('fix', '')})
    return out


def list_batches(db, kinds_prefix='dataset/', limit=200):
    return [dict(r, counts=json.loads(r['counts_json'] or '{}')) for r in db.execute(
        "SELECT id, kind, dataset_id, file_name, file_sha256, mode, status, counts_json, created_by, created_at, "
        "committed_by, committed_at, coverage_from, coverage_to, error, undone_by, undone_at FROM main.import_batches "
        "WHERE kind LIKE ? ORDER BY created_at DESC LIMIT ?", (kinds_prefix + '%', limit))]


def pending_review_count(db):
    return db.execute("SELECT COUNT(*) FROM main.import_batches WHERE status='awaiting_review'").fetchone()[0]


def set_decisions(db, batch_id, decisions, user, can_manage):
    """F.7.6: ticks per (batch, record key, kind) survive a re-preview."""
    b = _batch_row(db, batch_id)
    if b['status'] not in COMMITTABLE:
        raise ApiError('batch_not_committable', f"Batch is {b['status']}", status=409, status_now=b['status'])
    now = _iso(_now())
    with core.immediate(db):
        for d in decisions:
            kind = d.get('kind', 'reactivate')
            if kind == 'sensitive' and d.get('value', True) and not (d.get('reason') or '').strip():
                raise ApiError('reason_required', 'A sensitive change needs a reason (B.3)', record_key=d['record_key'])
            if kind in ('reactivate', 'accept_drop', 'reviewed_month') and not can_manage:
                raise ApiError('forbidden_capability', 'Reactivating records requires datasets.manage (dept_admin)',
                               status=403, capability='datasets.manage', granted_by='dept_admin')
            db.execute('INSERT OR REPLACE INTO main.import_decisions(batch_id,record_key,kind,value_json,reason,'
                       'decided_by,decided_at,basis_hash) VALUES(?,?,?,?,?,?,?,?)',
                       (batch_id, d['record_key'], kind, json.dumps(bool(d.get('value', True))),
                        d.get('reason', ''), user.get('username', ''), now, b['outcome_digest']))


def submit_review(db, batch_id):
    b = _batch_row(db, batch_id)
    if b['status'] != 'previewed':
        raise ApiError('batch_not_committable', f"Batch is {b['status']}", status=409, status_now=b['status'])
    days = _env_int('MPCP_REVIEW_PAUSE_DAYS', 7)
    with core.immediate(db):
        db.execute("UPDATE main.import_batches SET status='awaiting_review', expires_at=? WHERE id=?",
                   (_iso(_now() + datetime.timedelta(days=days)), batch_id))


# ── commit ─────────────────────────────────────────────────────────────────

def _cas_committing(db, batch_id):
    """Short transaction: previewed/awaiting_review -> committing (E3, E4)."""
    with core.immediate(db):
        cur = db.execute("UPDATE main.import_batches SET status='committing', committing_pid=?, committing_host=?, "
                         "committing_started_at=? WHERE id=? AND status IN ('previewed','awaiting_review') "
                         "AND (status='awaiting_review' OR expires_at >= ?)",
                         (os.getpid(), socket.gethostname(), _iso(_now()), batch_id, _iso(_now())))
        return cur.rowcount == 1


def _release(db, batch_id, status, error=None):
    with core.immediate(db):
        db.execute("UPDATE main.import_batches SET status=?, error=?, committing_pid=NULL, committing_host=NULL "
                   "WHERE id=? AND status='committing'", (status, error, batch_id))


def commit(db, cfg, user, batch_id, master_path=None, backup_id=None, replace_reason=None):
    """Commit a previewed batch. Idempotent: a committed batch returns its stored result."""
    b = _batch_row(db, batch_id)
    if b['status'] == 'committed':
        return dict(get_batch(db, batch_id), replayed=True)
    if b['status'] == 'committing':
        raise import_running_error(dict(b))
    if b['status'] in COMMITTABLE and b['status'] == 'previewed' and b['expires_at'] < _iso(_now()):
        raise ApiError('batch_expired', 'This preview expired (24 h); upload the file again', status=410)
    if b['status'] not in COMMITTABLE:
        raise ApiError('batch_not_committable', f"Batch is {b['status']}; open it from Import History",
                       status=409, status_now=b['status'])
    stored_counts = json.loads(b['counts_json'] or '{}')
    if stored_counts.get('duplicate'):
        raise ApiError('duplicate_key_in_file', f"{stored_counts['duplicate']} rows share a key; fix the file and "
                       'upload it again', status=409)
    other = running(db)
    if other and other['id'] != batch_id:
        raise import_running_error(other)
    if not _cas_committing(db, batch_id):
        b = _batch_row(db, batch_id)
        if b['status'] == 'committed':
            return dict(get_batch(db, batch_id), replayed=True)
        if b['status'] == 'committing':
            raise import_running_error(dict(b))
        raise ApiError('batch_expired' if b['status'] == 'expired' else 'batch_not_committable',
                       f"Batch is {b['status']}", status=409, status_now=b['status'])
    try:
        return _commit_locked(db, cfg, user, b, master_path, backup_id, replace_reason)
    except BaseException as e:
        code = getattr(e, 'code', None)
        if code in ('preview_stale', 'decisions_required'):  # recoverable: the user can re-preview or decide
            _release(db, batch_id, b['status'])
        else:
            _release(db, batch_id, 'failed', getattr(e, 'detail', None) or str(e)[:200])
        raise


def _commit_locked(db, cfg, user, b, master_path, backup_id=None, replace_reason=None):
    batch_id = b['id']
    # everything except the writes happens before BEGIN IMMEDIATE (E1)
    defn = DS.runtime_definition(db, b['dataset_id'])
    refs = DS.Refs(db)
    if not b['stored_path'] or not os.path.exists(b['stored_path']):
        raise ApiError('batch_expired', 'The stored rows of this preview are gone; upload the file again', status=410)
    chk, checked = _read_mapped_csv(b['stored_path'], defn, refs)
    window = _window_of(b)
    summary = chk.summary(window)
    existing = DS.existing_map(db, defn['id'])
    decisions = _decisions(db, batch_id)
    entries, counts = DS.classify(checked, chk.duplicates(), existing, b['mode'], window, decisions, refs.locked)
    # stale check (E6): decisions only turn 'skipped' into 'reactivated', so compare without them
    entries0, _ = DS.classify(checked, chk.duplicates(), existing, b['mode'], window, {}, refs.locked)
    for e in entries:
        if e['outcome'] == 'deactivated':
            e['replace_reason'] = replace_reason
    ticked = _months_ticked(db, batch_id)
    stale = []
    old_basis = json.loads(b['basis_json'] or '{}')
    new_basis = _basis(defn, refs)
    for part in ('definition_version', 'cps', 'refs'):
        if old_basis.get(part) != new_basis.get(part):
            stale.append({'definition_version': 'the dataset definition', 'cps': 'the CP links',
                          'refs': 'ownership or FY locks'}[part])
    if DS.digest(entries0) != b['outcome_digest']:
        stale.append('the stored records')
    if stale:
        raise ApiError('preview_stale', f"Changed since your preview: {', '.join(stale)}. Preview again.",
                       status=409, changed=stale)
    if counts.get('duplicate'):
        raise ApiError('duplicate_key_in_file', f"{counts['duplicate']} rows share a key; fix the file",
                       status=409)
    blocking = [f for f in summary['file_findings'] if f.get('severity') not in ('warning', 'review')]
    if blocking:
        raise ApiError(blocking[0]['code'], blocking[0]['fix'], status=409)
    drop = _drop_finding(db, defn['id'], window, summary['rows']) if b['mode'] != 'full_replace' else None
    if drop:
        accepted = db.execute("SELECT 1 FROM main.import_decisions WHERE batch_id=? AND kind='accept_drop' "
                              "AND value_json='true'", (batch_id,)).fetchone()
        if not accepted:
            raise ApiError('decisions_required', f"{drop['detail']}; a dataset admin must accept the drop",
                           status=409, decisions=['accept_drop'])
        summary['file_findings'].append(drop)
    counts_d = _counts(summary, counts, entries)
    # reconciliation (T25 part 1): every file row has exactly one outcome
    file_outcomes = sum(counts_d[k] for k in ('new', 'updated', 'unchanged', 'reactivated', 'skipped', 'rejected',
                                              'duplicate'))
    if file_outcomes != counts_d['file_rows']:
        raise ApiError('reconciliation_failed', 'Row outcomes do not add up to the file rows; nothing was written',
                       status=500, counted=file_outcomes, file_rows=counts_d['file_rows'])
    if master_path:
        core.attach(db, master_path, 'master')
    cache_kib = _env_int('MPCP_IMPORT_CACHE_MB', 256) * 1024
    db.execute(f'PRAGMA cache_size = -{cache_kib}')
    db.execute('PRAGMA temp_store = MEMORY')
    try:
        with core.immediate(db):
            written = DS.apply(db, defn['id'], batch_id, entries, user.get('username', ''))
            # derivation into perf in the same transaction (C.1), then reconciliation (T25)
            derived = DV.derive(db, DV.keys_from_entries(entries), batch_id=batch_id, ticked_months=ticked,
                                locked=refs.locked)
            DV.reconcile(db, [c['key'] for c in derived['changed']] + [r['key'] for r in derived['removed']])
            for ch in derived['changed']:
                written.append((None, 'perf', '/'.join(ch['key']), 'updated' if ch['before'] else 'new', '',
                                ch['before'], {'total': ch['after'][0], 'compliant': ch['after'][1],
                                               'status': ch['after'][2]}))
            for rm in derived['removed']:
                written.append((None, 'perf', '/'.join(rm['key']), 'removed', 'no counted records left',
                                rm['before'], None))
            for h in derived['held']:
                written.append((None, 'perf_held', '/'.join(h['key']), 'skipped', h['reason'], None, None))
            for k in derived['conflicts']:
                written.append((None, 'perf_conflict', '/'.join(k), 'skipped', 'manual result exists', None, None))
            db.execute('DELETE FROM main.import_batch_rows WHERE batch_id=?', (batch_id,))
            for row_no, entity, key, outcome, reason, before, after in written:
                db.execute('INSERT INTO main.import_batch_rows(batch_id,row_no,entity,record_key,outcome,reason,'
                           'before_json,after_json) VALUES(?,?,?,?,?,?,?,?)',
                           (batch_id, row_no, entity, key, outcome, reason,
                            json.dumps(before, default=str) if before is not None else None,
                            json.dumps(after, default=str) if after is not None else None))
            effect = {'changes': len(derived['changed']) + len(derived['removed']),
                      'removed': len(derived['removed']), 'c_to_nc': derived['c_to_nc'],
                      'nc_to_c': derived['nc_to_c'], 'conflicts': len(derived['conflicts']),
                      'held': len(derived['held']), 'months_held': derived['months_held'],
                      'locked': len(derived['locked'])}
            summary['effect'] = effect
            res = {'summary': summary, 'file': json.loads(b['result_json'] or '{}').get('file', {}),
                   'commit': {'counts': counts_d, 'effect': effect}}
            db.execute("UPDATE main.import_batches SET status='committed', counts_json=?, result_json=?, "
                       "committed_by=?, committed_at=?, committing_pid=NULL, committing_host=NULL, backup_id=? "
                       "WHERE id=?",
                       (json.dumps(counts_d), json.dumps(res), user.get('username', ''), _iso(_now()), backup_id,
                        batch_id))
            # audit last, so master.db is locked only for milliseconds (E2)
            audit_service.log_audit('DATASET_IMPORT', 'dataset', defn['code'],
                                    f"{batch_id}: {counts_d['new']} new, {counts_d['updated']} updated, "
                                    f"{counts_d['unchanged']} unchanged, {counts_d['reactivated']} reactivated, "
                                    f"{counts_d['missing']} missing, {counts_d['rejected']} rejected",
                                    conn=db if master_path else None, entity='import_batch', new=counts_d)
    finally:
        db.execute('PRAGMA cache_size = -2000')
    return get_batch(db, batch_id)


# ── undo ───────────────────────────────────────────────────────────────────

def undo(db, user, batch_id, reason, master_path=None):
    if not reason:
        raise ApiError('reason_required', 'A reason is required to undo a batch')
    b = _batch_row(db, batch_id)
    if b['status'] != 'committed':
        raise ApiError('batch_not_committable', f"Only a committed batch can be undone; this one is {b['status']}",
                       status=409, status_now=b['status'])
    other = running(db)
    if other:
        raise import_running_error(other)
    rows = db.execute('SELECT * FROM main.import_batch_rows WHERE batch_id=? ORDER BY id', (batch_id,)).fetchall()
    if master_path:
        core.attach(db, master_path, 'master')
    with core.immediate(db):
        ids = [json.loads(r['after_json'] or '{}').get('id') for r in rows if r['entity'].startswith('ds_record')]
        keys = set()
        for rid in ids:  # where the batch left each record (E7: re-derive both the old and the new key)
            cur = db.execute('SELECT emp_id, cp_id, period_key FROM main.ds_records WHERE id=?', (rid,)).fetchone()
            if cur and cur[2]:
                keys.add(tuple(cur))
        DS.undo(db, dict(b), rows, user.get('username', ''), reason)
        for r in rows:
            if not r['entity'].startswith('ds_record'):
                continue
            before = json.loads(r['before_json'] or 'null') or {}
            if before.get('period_key'):
                keys.add((before['emp_id'], before['cp_id'], before['period_key']))
            rid = json.loads(r['after_json'] or '{}').get('id')
            cur = db.execute('SELECT emp_id, cp_id, period_key FROM main.ds_records WHERE id=?', (rid,)).fetchone()
            if cur and cur[2]:
                keys.add(tuple(cur))
        DV.derive(db, keys, batch_id=batch_id, force_reviewed=True)
        db.execute("UPDATE main.import_batches SET status='rolled_back', undone_by=?, undone_at=?, undo_reason=? "
                   "WHERE id=?", (user.get('username', ''), _iso(_now()), reason, batch_id))
        audit_service.log_audit('IMPORT_UNDO', 'import_batch', batch_id, f'Undo {b["kind"]}: {reason}',
                                conn=db if master_path else None, reason=reason)
    return get_batch(db, batch_id)


# ── downloads ──────────────────────────────────────────────────────────────

_FORMULA = ('=', '+', '-', '@', '\t', '\r')


def csv_safe(v):
    """C.10 E26: a string cell starting with = + - @ tab or CR is prefixed with '."""
    if isinstance(v, str) and v.startswith(_FORMULA):
        return "'" + v
    return v


def rejected_csv(db, batch_id):
    import io
    _batch_row(db, batch_id)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(['row_no', 'record_key', 'reason_code', 'value', 'fix'])
    for r in db.execute("SELECT row_no, record_key, outcome, reason FROM main.import_batch_rows WHERE batch_id=? "
                        "AND outcome IN ('rejected','duplicate') ORDER BY row_no", (batch_id,)):
        if r['outcome'] == 'duplicate':
            w.writerow([r['row_no'], csv_safe(r['record_key'] or ''), 'duplicate_key', '',
                        csv_safe(R.FIXES['duplicate_key'])])
            continue
        for code in (r['reason'] or '').split(', '):
            code = code.strip() or 'rejected'
            if ' ' in code:
                code, value = 'rejected', code
            else:
                value = ''
            w.writerow([r['row_no'], csv_safe(r['record_key'] or ''), code, csv_safe(value),
                        csv_safe(R.FIXES.get(code, ''))])
    return buf.getvalue()


def expected_columns_csv(defn):
    import io
    buf = io.StringIO()
    w = csv.writer(buf)
    cols = DS.OUT_COLS + list(defn.get('keep', []))
    w.writerow(cols)
    example = {'Company': sorted(defn['companies'])[0] if defn['companies'] else 'STPL', 'Doc_No': 'GDR-0001',
               'Doc_Line': '10000' if defn['with_line'] else '', 'CP_Ref': sorted(defn['cps'])[0] if defn['cps'] else '',
               'Emp_Code': 'EMP-001', 'Event_Date': '2026-04-15', 'Branch_Code': 'BIR', 'Sector_Code': 'WhBAT',
               'Status': 'C', 'Raw_Status': 'C', 'FY': '', 'Window_From': '2026-04-01', 'Window_To': '2026-04-30'}
    w.writerow([csv_safe(example.get(c, '')) for c in cols])
    return buf.getvalue()
