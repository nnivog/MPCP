"""Performance datasets (MPCP_DATA_MANAGEMENT_PLAN.md C.0-C.5, C.7, C.10).

This module owns everything about dataset tables (perf_datasets, ds_records,
ds_record_history, ds_cp_links). The import engine owns the batch lifecycle and
calls the four adapter steps here: read_file -> classify -> apply -> undo.

The row checks (Checker) are the same code the DM-0 probe runs, so a file the
probe passes is classified the same way on import.
"""
import collections
import datetime
import hashlib
import json

from services import calendar_service as cal
from services import dataset_rules as R
from services.errors import ApiError

OUT_COLS = ['Company', 'Doc_No', 'Doc_Line', 'CP_Ref', 'Emp_Code', 'Event_Date', 'Branch_Code', 'Sector_Code',
            'Status', 'Raw_Status', 'FY', 'Window_From', 'Window_To']


def _now():
    return datetime.datetime.now().isoformat(timespec='seconds')


def _sha(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


# ── definitions ────────────────────────────────────────────────────────────

def _defn_from_json(code, d, cps):
    key = d.get('key', 'Doc_No+Doc_Line')
    return {'code': code, 'key': key, 'with_line': R.KEYS[key],
            'companies': {R.canon_code(c) for c in d.get('companies', [])},
            'cps': {R.canon_code(c) for c in cps},
            'owner_check': d.get('owner_check', 'reject'), 'date_format': d.get('date_format') or None,
            'keep': list(d.get('keep') or []), 'window': d.get('window', 'columns')}


def validate_definition(d, partial=False):
    """Normalise a definition body from the API (plan C.2). Raises ApiError."""
    out = {}
    code = str(d.get('code', '')).strip().upper()
    if not partial:
        if not code or not all(c.isalnum() or c in '_-' for c in code):
            raise ApiError('bad_request', 'Dataset code is required: letters, digits, _ or -', field='code')
        out['code'] = code
    name = str(d.get('name', '')).strip()
    if not name:
        raise ApiError('bad_request', 'Dataset name is required', field='name')
    out['name'] = name
    key = d.get('key', 'Doc_No+Doc_Line')
    if key not in R.KEYS:
        raise ApiError('bad_request', f"key must be one of {', '.join(sorted(R.KEYS))}", field='key')
    out['key'] = key
    comps = d.get('companies') or []
    if isinstance(comps, str):
        comps = [c for c in comps.split(',')]
    comps = [R.canon_code(c) for c in comps if str(c).strip()]
    if not comps:
        raise ApiError('bad_request', 'At least one allowed company is required', field='companies')
    out['companies'] = comps
    cps = d.get('cps') or []
    if isinstance(cps, str):
        cps = cps.split(',')
    out['cps'] = sorted({R.canon_code(c) for c in cps if str(c).strip()})
    keep = d.get('keep') or []
    if isinstance(keep, str):
        keep = keep.split(',')
    out['keep'] = [k.strip() for k in keep if k.strip() and k.strip() not in OUT_COLS]
    owner_check = d.get('owner_check', 'reject')
    if owner_check not in ('reject', 'warn'):
        raise ApiError('bad_request', "owner_check must be 'reject' or 'warn'", field='owner_check')
    out['owner_check'] = owner_check
    window = d.get('window', 'columns')
    if window not in ('columns', 'report_range', 'manual'):
        raise ApiError('bad_request', "window must be 'columns', 'report_range' or 'manual'", field='window')
    out['window'] = window
    out['date_format'] = d.get('date_format') or None
    try:
        out['reviewed_month_lag'] = int(d.get('reviewed_month_lag', 1))
    except (TypeError, ValueError):
        raise ApiError('bad_request', 'reviewed_month_lag must be a whole number of months', field='reviewed_month_lag')
    out['source_system'] = str(d.get('source_system', '')).strip()
    return out


def _link_cps(db, dataset_id, cp_refs):
    """Replace this dataset's CP links. One active dataset per CP (cp_already_linked)."""
    ids = []
    for ref in cp_refs:
        row = db.execute('SELECT id FROM main.cps WHERE UPPER(ref)=? AND deleted_at IS NULL', (ref,)).fetchone()
        if not row:
            raise ApiError('cp_not_found', f'CP not found: {ref}', cp_ref=ref)
        other = db.execute('SELECT l.dataset_id, d.code FROM main.ds_cp_links l JOIN main.perf_datasets d '
                           'ON d.id=l.dataset_id AND d.is_current=1 WHERE l.cp_id=?', (row['id'],)).fetchone()
        if other and other['dataset_id'] != dataset_id:
            raise ApiError('cp_already_linked', f"CP {ref} is already fed by dataset {other['code']}",
                           status=409, cp_ref=ref, dataset=other['code'])
        ids.append(row['id'])
    db.execute('DELETE FROM main.ds_cp_links WHERE dataset_id=?', (dataset_id,))
    for cid in ids:
        db.execute('INSERT INTO main.ds_cp_links(cp_id, dataset_id) VALUES(?,?)', (cid, dataset_id))


def create_definition(db, body, user_name):
    d = validate_definition(body)
    if db.execute('SELECT 1 FROM main.perf_datasets WHERE code=?', (d['code'],)).fetchone():
        raise ApiError('duplicate_key', f"Dataset {d['code']} already exists", status=409, code=d['code'])
    did = 'ds_' + hashlib.sha1(d['code'].encode()).hexdigest()[:10]
    db.execute('INSERT INTO main.perf_datasets(id,version,code,name,kind,definition_json,active,is_current,'
               'created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)',
               (did, 1, d['code'], d['name'], 'event', json.dumps(d), 1, 1, user_name, _now()))
    _link_cps(db, did, d['cps'])
    return get_definition(db, did)


def update_definition(db, dataset_id, body, user_name):
    cur = _current_row(db, dataset_id)
    old = json.loads(cur['definition_json'])
    d = validate_definition(dict(body, code=cur['code']), partial=True)
    d['code'] = cur['code']
    if d['key'] != old.get('key'):
        raise ApiError('key_change_not_allowed', 'The record key cannot change; create a new dataset code instead',
                       status=409, current=old.get('key'), requested=d['key'])
    version = cur['version'] + 1
    db.execute('UPDATE main.perf_datasets SET is_current=0 WHERE id=?', (dataset_id,))
    db.execute('INSERT INTO main.perf_datasets(id,version,code,name,kind,definition_json,active,is_current,'
               'created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)',
               (dataset_id, version, cur['code'], d['name'], 'event', json.dumps(d), cur['active'], 1, user_name,
                _now()))
    if cur['active']:
        _link_cps(db, dataset_id, d['cps'])
    return get_definition(db, dataset_id)


def deactivate_definition(db, dataset_id):
    _current_row(db, dataset_id)
    db.execute('UPDATE main.perf_datasets SET active=0 WHERE id=?', (dataset_id,))
    db.execute('DELETE FROM main.ds_cp_links WHERE dataset_id=?', (dataset_id,))  # releases its CPs


def _current_row(db, dataset_id):
    row = db.execute('SELECT * FROM main.perf_datasets WHERE id=? AND is_current=1', (dataset_id,)).fetchone()
    if not row:
        raise ApiError('not_found', f'Dataset {dataset_id} not found')
    return row


def get_definition(db, dataset_id):
    row = _current_row(db, dataset_id)
    d = json.loads(row['definition_json'])
    linked = [r[0] for r in db.execute('SELECT c.ref FROM main.ds_cp_links l JOIN main.cps c ON c.id=l.cp_id '
                                       'WHERE l.dataset_id=? ORDER BY c.ref', (dataset_id,))]
    last = db.execute("SELECT id, committed_at, counts_json FROM main.import_batches WHERE dataset_id=? "
                      "AND status='committed' ORDER BY committed_at DESC LIMIT 1", (dataset_id,)).fetchone()
    n = db.execute('SELECT COUNT(*) FROM main.ds_records WHERE dataset_id=? AND deactivated_at IS NULL',
                   (dataset_id,)).fetchone()[0]
    return dict(d, id=row['id'], version=row['version'], code=row['code'], name=row['name'],
                active=bool(row['active']), linked_cps=linked, records=n,
                last_import=dict(last) if last else None, created_by=row['created_by'], created_at=row['created_at'])


def list_definitions(db):
    return [get_definition(db, r[0]) for r in
            db.execute('SELECT id FROM main.perf_datasets WHERE is_current=1 ORDER BY code')]


def runtime_definition(db, dataset_id):
    """The definition used to check rows: JSON settings plus the live CP links (E19)."""
    row = _current_row(db, dataset_id)
    if not row['active']:
        raise ApiError('dataset_inactive', f"Dataset {row['code']} is deactivated", status=409)
    d = json.loads(row['definition_json'])
    cps = [r[0] for r in db.execute('SELECT c.ref FROM main.ds_cp_links l JOIN main.cps c ON c.id=l.cp_id '
                                    'WHERE l.dataset_id=?', (dataset_id,))]
    out = _defn_from_json(row['code'], d, cps)
    out.update(id=row['id'], version=row['version'], name=row['name'])
    return out


def definition_from_file(d):
    """Probe: a definition from a JSON file or inline flags (no DB)."""
    return _defn_from_json(d.get('code', ''), d, d.get('cps', []))


# ── reference data (loaded once; C.10 E1) ──────────────────────────────────

class Refs:
    def __init__(self, conn):
        q = conn.execute
        self.emps = collections.defaultdict(list)       # EMP_CODE -> [(id, deleted_at)]
        for eid, code, deleted in q('SELECT id, emp_code, deleted_at FROM main.employees'):
            if code:
                self.emps[R.canon_code(code)].append((eid, deleted))
        self.cps = {}                                     # CP_REF -> (id, status, deleted_at)
        for cid, ref, status, deleted in q('SELECT id, ref, status, deleted_at FROM main.cps'):
            k = R.canon_code(ref)
            if k not in self.cps or self.cps[k][2]:
                self.cps[k] = (cid, status or 'active', deleted)
        self.owners = collections.defaultdict(list)     # cp_id -> [(emp_id, from, to)]
        for cp_id, emp_id, vf, vt in q("SELECT cp_id, emp_id, valid_from, valid_to FROM main.cp_assignments "
                                       "WHERE responsibility='owner'"):
            self.owners[cp_id].append((emp_id, vf or '1900-01-01', vt))
        self.locations = {R.canon_code(c): lid for lid, c in q('SELECT id, code FROM main.locations')}
        self.sectors = {R.canon_code(c): sid for sid, c in q('SELECT id, code FROM main.sectors')}
        self.emp_locs = collections.defaultdict(set)
        for e, loc in q('SELECT emp_id, loc_id FROM main.emp_locations'):
            self.emp_locs[e].add(loc)
        self.emp_secs = collections.defaultdict(set)
        for e, s in q('SELECT emp_id, sector_id FROM main.emp_sectors'):
            self.emp_secs[e].add(s)
        self.locked = {fy for fy, locked in q('SELECT fy, locked FROM main.perf_cache') if locked}

    def owner_rows(self, cp_id, emp_ids, day):
        d = day.isoformat()
        return [e for e, vf, vt in self.owners.get(cp_id, ())
                if e in emp_ids and vf <= d and (vt is None or vt == '' or vt >= d)]

    def basis(self, cp_ids):
        """Hash of the ownership rows and FY locks the checks used (stale-preview basis, E6)."""
        return _sha({'owners': sorted((c, sorted(self.owners.get(c, []), key=str)) for c in sorted(cp_ids)),
                     'locked': sorted(self.locked)})


# ── row checks shared with the probe ───────────────────────────────────────

class Checker:
    """Checks C.0 rows one by one and keeps the probe's aggregates.
    row() returns a dict: values (canonical C.0 + kept columns), key, reasons,
    warnings, and for valid rows emp_id, cp_id, event_date, fy, period_key."""

    def __init__(self, header, defn, refs=None):
        self.defn, self.refs = defn, refs
        self.idx = {h.strip().lower(): i for i, h in enumerate(header) if h and h.strip()}
        required = list(R.REQUIRED) + (['Doc_Line'] if defn['with_line'] else [])
        self.missing = [c for c in required if c.lower() not in self.idx]
        self.rejects = collections.defaultdict(collections.Counter)
        self.warnings = collections.Counter()
        self.keys = collections.defaultdict(list)
        self.gaps = {}
        self.windows = set()
        self.days = collections.Counter()
        self.rows = self.rows_rejected = 0
        self.dmin = self.dmax = None

    def col(self, values, name):
        i = self.idx.get(name.lower())
        return values[i] if i is not None and i < len(values) else None

    def row(self, row_no, values):
        defn, refs = self.defn, self.refs
        self.rows += 1
        reasons, warns = [], []

        def reject(code, value):
            reasons.append(code)
            self.rejects[code][R.canon(value) or '(blank)'] += 1

        def warn(code):
            warns.append(code)
            self.warnings[code] += 1

        company, cp_ref = R.canon_code(self.col(values, 'Company')), R.canon_code(self.col(values, 'CP_Ref'))
        doc_no, doc_line = R.canon(self.col(values, 'Doc_No')), R.canon(self.col(values, 'Doc_Line'))
        line_in_key = doc_line if defn['with_line'] else ''
        key = None
        if not doc_no or (defn['with_line'] and not doc_line):
            reject('missing_key', f'{doc_no}|{doc_line}')
        else:
            key = R.record_key(company, doc_no, line_in_key, cp_ref)
            self.keys[key].append(row_no)
        if company not in defn['companies']:
            reject('company_not_allowed', company)
        if cp_ref not in defn['cps']:
            reject('cp_not_linked', cp_ref)
        status = R.norm_status(self.col(values, 'Status'))
        if status is None:
            reject('invalid_status', self.col(values, 'Status'))
        wf, wt = self.col(values, 'Window_From'), self.col(values, 'Window_To')
        if wf is not None or wt is not None:
            self.windows.add((R.canon(wf), R.canon(wt)))
        day, date_err = R.parse_date(self.col(values, 'Event_Date'), defn['date_format'])
        conv = None
        if date_err:
            reject(date_err, self.col(values, 'Event_Date'))
        else:
            self.days[day] += 1
            self.dmin = day if self.dmin is None or day < self.dmin else self.dmin
            self.dmax = day if self.dmax is None or day > self.dmax else self.dmax
            try:
                conv = cal.ad_to_bs(day)
            except ApiError:
                reject('date_out_of_range', day.isoformat())
            if conv and refs is not None and conv['fy'] in refs.locked:
                reject('fy_locked', conv['fy'])
            fy_col = R.canon(self.col(values, 'FY'))
            if conv and fy_col and fy_col != conv['fy']:
                warn('fy_mismatch')

        emp_code = R.canon_code(self.col(values, 'Emp_Code'))
        branch, sector = R.canon_code(self.col(values, 'Branch_Code')), R.canon_code(self.col(values, 'Sector_Code'))
        emp_id = cp_id = None
        if refs is not None:
            if branch not in refs.locations:
                reject('unknown_branch', branch)
            if sector not in refs.sectors:
                reject('unknown_sector', sector)
            cp = refs.cps.get(cp_ref)
            if cp_ref in defn['cps'] and (cp is None or cp[2]):
                reject('unknown_cp', cp_ref)
            elif cp and cp[1] != 'active':
                warn('cp_closed_today')
            if cp and not cp[2]:
                cp_id = cp[0]
            emp_rows = refs.emps.get(emp_code, [])
            if not emp_rows:
                reject('unknown_emp', emp_code)
            elif cp_id and day:
                owners = refs.owner_rows(cp_id, {e for e, _ in emp_rows}, day)
                if len(set(owners)) > 1:
                    reject('ambiguous_emp', emp_code)
                elif not owners:
                    if defn['owner_check'] == 'reject':
                        reject('not_owner_on_date', f'{emp_code} on {cp_ref}')
                    else:
                        # no ownership row to pick the employee: the code must still name exactly
                        # one employee, else the row has no emp_id and ds_records.emp_id is NOT NULL
                        cands = [e for e, gone in emp_rows if not gone] or [e for e, _ in emp_rows]
                        if len(cands) == 1:
                            warn('not_owner_on_date')
                            emp_id = cands[0]
                        else:
                            reject('ambiguous_emp', emp_code)
                    g = self.gaps.setdefault((emp_code, cp_ref), {'emp': emp_code, 'cp': cp_ref,
                                                                  'earliest': day.isoformat(), 'rows': 0})
                    g['rows'] += 1
                    g['earliest'] = min(g['earliest'], day.isoformat())
                else:
                    emp_id = owners[0]
                if emp_id:
                    if dict(emp_rows).get(emp_id):
                        warn('emp_inactive_today')
                    loc_id, sec_id = refs.locations.get(branch), refs.sectors.get(sector)
                    if loc_id and loc_id not in refs.emp_locs.get(emp_id, ()):
                        warn('emp_not_linked_branch')
                    if sec_id and sec_id not in refs.emp_secs.get(emp_id, ()):
                        warn('emp_not_linked_sector')
        if reasons:
            self.rows_rejected += 1
        canon_vals = {'Company': company, 'Doc_No': doc_no, 'Doc_Line': doc_line, 'CP_Ref': cp_ref,
                      'Emp_Code': emp_code, 'Event_Date': day.isoformat() if day else R.canon(self.col(values, 'Event_Date')),
                      'Branch_Code': branch, 'Sector_Code': sector,
                      'Status': status or R.canon(self.col(values, 'Status')),
                      'Raw_Status': R.canon(self.col(values, 'Raw_Status')), 'FY': R.canon(self.col(values, 'FY')),
                      'Window_From': R.canon(wf), 'Window_To': R.canon(wt)}
        for k in defn.get('keep', []):
            canon_vals[k] = R.canon(self.col(values, k))
        return {'row_no': row_no, 'values': canon_vals, 'key': key, 'reasons': reasons, 'warnings': warns,
                'emp_id': emp_id, 'cp_id': cp_id, 'status': status,
                'event_date': day.isoformat() if day else None,
                'fy': conv['fy'] if conv else None,
                'period_key': cal.period_key(conv['fy'], conv['bs_month']) if conv else None}

    def duplicates(self):
        return {k: v for k, v in self.keys.items() if len(v) > 1}

    def window(self, manual=None, report_range=None):
        """Coverage window (C.5): columns, else manual, else the ReportRange table."""
        if len(self.windows) == 1:
            w = next(iter(self.windows))
        elif manual and manual[0] and manual[1]:
            w = manual
        elif report_range:
            w = (R.canon(report_range[0]), R.canon(report_range[1]))
        else:
            return None
        a, b = R.parse_date(w[0])[0], R.parse_date(w[1])[0]
        return (a, b) if a and b else None

    def summary(self, window=None):
        dups = self.duplicates()
        rejects = {k: dict(v.most_common()) for k, v in sorted(self.rejects.items())}
        if dups:
            rejects['duplicate_key'] = {k: len(v) for k, v in dups.items()}
        warnings = dict(self.warnings)
        findings = []
        if len(self.windows) > 1:
            findings.append({'code': 'window_inconsistent', 'values': sorted(self.windows)[:10],
                             'fix': 'Window_From/Window_To must be the same on every row'})
        if window and self.dmin and self.dmax:
            w0, w1 = window
            outside = sum(n for d, n in self.days.items() if d < w0 or d > w1)
            if outside:
                warnings['outside_window'] = outside
            span, wspan = (self.dmax - self.dmin).days + 1, (w1 - w0).days + 1
            if wspan > 0 and span * 2 < wspan:
                findings.append({'code': 'short_span', 'severity': 'warning',
                                 'detail': f'Event_Date covers {span} of {wspan} window days',
                                 'fix': 'check the export is complete before importing'})
        return {'rows': self.rows, 'rows_rejected': self.rows_rejected,
                'duplicates': [{'key': k, 'rows': v} for k, v in dups.items()],
                'event_date': {'min': self.dmin.isoformat() if self.dmin else None,
                               'max': self.dmax.isoformat() if self.dmax else None},
                'window': {'from': window[0].isoformat(), 'to': window[1].isoformat()} if window else None,
                'rejects': rejects, 'warnings': warnings,
                'owner_gaps': sorted(self.gaps.values(), key=lambda g: (g['emp'], g['cp'])),
                'file_findings': findings}


def row_hash(values):
    """Hash of the non-key columns (C.3): a change to any of them is an update."""
    keyless = {k: v for k, v in values.items() if k not in ('Company', 'Doc_No', 'Doc_Line', 'CP_Ref',
                                                            'Window_From', 'Window_To')}
    return _sha(keyless)


# ── classification against stored records ──────────────────────────────────

def existing_map(db, dataset_id):
    """record_key -> state of every stored record of the dataset (one query, E1)."""
    out = {}
    for r in db.execute('SELECT id, record_key, row_hash, data_json, event_date, period_key, emp_id, cp_id, '
                        'status, missing_since, deactivated_at, deactivated_by, deactivated_reason '
                        'FROM main.ds_records WHERE dataset_id=?', (dataset_id,)):
        out[r['record_key']] = dict(r)
    return out


def classify(checked, dups, existing, mode, window, decisions, locked=()):
    """Outcome per file row plus the missing / flag-clear entries.
    checked: list of Checker.row() dicts. decisions: {record_key: True} reactivations ticked.
    Returns (entries, counts). Each entry: row_no, record_key, outcome, reason, entity."""
    entries, counts = [], collections.Counter()
    seen = set()
    for c in checked:
        k = c['key']
        if k:
            seen.add(k)   # the key is in the file even when its row is rejected or duplicated
        if k and k in dups:
            entries.append(dict(c, outcome='duplicate', reason='key appears more than once in this file'))
            counts['duplicate'] += 1
            continue
        if c['reasons']:
            entries.append(dict(c, outcome='rejected', reason=', '.join(c['reasons'])))
            counts['rejected'] += 1
            continue
        ex = existing.get(k)
        h = row_hash(c['values'])
        c = dict(c, row_hash=h)
        if ex is None:
            outcome = 'new'
        elif ex['deactivated_at']:
            outcome = 'reactivated' if decisions.get(k) else 'skipped'
            c['reason'] = f"was deactivated: {ex['deactivated_reason'] or ''}".strip()
            c['needs_decision'] = True
        elif mode == 'insert_only':
            outcome = 'rejected'
            c['reason'] = 'exists'
        elif ex['row_hash'] == h:
            outcome = 'unchanged'
        else:
            outcome = 'updated'
        if outcome in ('updated', 'reactivated') and ex and ex['period_key'] and ex['period_key'].split('/M')[0] in locked:
            outcome = 'rejected'   # E7: a record cannot move out of a locked FY
            c['reason'] = 'fy_locked'
            c.pop('needs_decision', None)
        if outcome == 'unchanged' and ex and ex['missing_since']:
            entries.append({'row_no': None, 'key': k, 'outcome': 'flag_cleared', 'entity': 'ds_record_flag',
                            'before': {'missing_since': ex['missing_since']}})
        counts[outcome] += 1
        entries.append(dict(c, outcome=outcome, existing=ex))
    if window:
        w0, w1 = window[0].isoformat(), window[1].isoformat()
        for k, ex in existing.items():
            if mode == 'full_replace':
                if (k not in seen and not ex['deactivated_at'] and ex['event_date'] and w0 <= ex['event_date'] <= w1):
                    entries.append({'row_no': None, 'key': k, 'outcome': 'deactivated', 'entity': 'ds_record',
                                    'reason': 'not in the replacement file', 'existing': ex})
                    counts['deactivated'] += 1
            elif (k not in seen and not ex['deactivated_at'] and not ex['missing_since']
                    and ex['event_date'] and w0 <= ex['event_date'] <= w1):
                entries.append({'row_no': None, 'key': k, 'outcome': 'missing', 'entity': 'ds_record_flag',
                                'reason': 'in MPCP, inside the window, not in this file', 'existing': ex})
                counts['missing'] += 1
    return entries, counts


def digest(entries):
    """SHA-256 of the per-row outcome vector (unchanged rows are not stored; E6)."""
    return _sha(sorted((e.get('row_no') or 0, e.get('key') or '', e['outcome']) for e in entries))


# ── commit ─────────────────────────────────────────────────────────────────

def _data_json(c):
    return json.dumps(c['values'], ensure_ascii=False, sort_keys=True)


def apply(db, dataset_id, batch_id, entries, user_name):
    """Write the classified entries inside the caller's transaction. Returns the
    import_batch_rows to store (undo needs before and after images)."""
    now = _now()
    out = []
    for e in entries:
        o, k = e['outcome'], e.get('key')
        if o == 'new':
            v = e['values']
            cur = db.execute('INSERT INTO main.ds_records(dataset_id,record_key,row_hash,data_json,company,event_date,'
                             'period_key,fy,location_code,sector_code,cp_id,emp_id,status,raw_status,first_batch,'
                             'last_batch) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                             (dataset_id, k, e['row_hash'], _data_json(e), v['Company'], e['event_date'],
                              e['period_key'], e['fy'], v['Branch_Code'], v['Sector_Code'], e['cp_id'], e['emp_id'],
                              e['status'], v['Raw_Status'], batch_id, batch_id))
            out.append((e['row_no'], 'ds_record', k, 'new', '', None, {'id': cur.lastrowid, 'row_hash': e['row_hash']}))
        elif o in ('updated', 'reactivated'):
            ex = e['existing']
            v = e['values']
            if ex['row_hash'] != e['row_hash']:
                db.execute('INSERT INTO main.ds_record_history(record_id,batch_id,old_hash,old_data_json,changed_at) '
                           'VALUES(?,?,?,?,?)', (ex['id'], batch_id, ex['row_hash'], ex['data_json'], now))
            db.execute('UPDATE main.ds_records SET row_hash=?, data_json=?, company=?, event_date=?, period_key=?, '
                       'fy=?, location_code=?, sector_code=?, cp_id=?, emp_id=?, status=?, raw_status=?, last_batch=?, '
                       'missing_since=NULL, deactivated_at=NULL, deactivated_by=NULL, deactivated_reason=NULL '
                       'WHERE id=?',
                       (e['row_hash'], _data_json(e), v['Company'], e['event_date'], e['period_key'], e['fy'],
                        v['Branch_Code'], v['Sector_Code'], e['cp_id'], e['emp_id'], e['status'], v['Raw_Status'],
                        batch_id, ex['id']))
            before = {k2: ex[k2] for k2 in ('id', 'row_hash', 'data_json', 'event_date', 'period_key', 'emp_id',
                                             'cp_id', 'status', 'missing_since', 'deactivated_at', 'deactivated_by',
                                             'deactivated_reason')}
            out.append((e['row_no'], 'ds_record', k, o, e.get('reason', ''), before,
                        {'id': ex['id'], 'row_hash': e['row_hash']}))
        elif o == 'deactivated':
            ex = e['existing']
            reason = f"full replacement {batch_id}" + (f": {e.get('replace_reason')}" if e.get('replace_reason') else '')
            db.execute('UPDATE main.ds_records SET deactivated_at=?, deactivated_by=?, deactivated_reason=? WHERE id=?',
                       (now, user_name, reason, ex['id']))
            out.append((None, 'ds_record', k, 'deactivated', e.get('reason', ''),
                        {'id': ex['id'], 'deactivated_at': None, 'deactivated_by': None, 'deactivated_reason': None},
                        {'id': ex['id'], 'deactivated_at': now, 'row_hash': ex['row_hash']}))
        elif o == 'missing':
            ex = e['existing']
            db.execute('UPDATE main.ds_records SET missing_since=? WHERE id=?', (batch_id, ex['id']))
            out.append((None, 'ds_record_flag', k, 'missing', e.get('reason', ''), {'id': ex['id'], 'missing_since': None},
                        {'id': ex['id'], 'missing_since': batch_id}))
        elif o == 'flag_cleared':
            rid = db.execute('SELECT id FROM main.ds_records WHERE dataset_id=? AND record_key=?',
                             (dataset_id, k)).fetchone()[0]
            db.execute('UPDATE main.ds_records SET missing_since=NULL WHERE id=?', (rid,))
            out.append((None, 'ds_record_flag', k, 'flag_cleared', '', dict(e['before'], id=rid),
                        {'id': rid, 'missing_since': None}))
        elif o in ('rejected', 'duplicate', 'skipped'):
            out.append((e.get('row_no'), 'file_row', k, o, e.get('reason', ''), None, None))
    return out


def deactivate_records(db, dataset_id, keys, reason, user_name):
    if not reason:
        raise ApiError('reason_required', 'A reason is required to deactivate records')
    now = _now()
    n = 0
    for k in keys:
        cur = db.execute('UPDATE main.ds_records SET deactivated_at=?, deactivated_by=?, deactivated_reason=? '
                         'WHERE dataset_id=? AND record_key=? AND deactivated_at IS NULL',
                         (now, user_name, reason, dataset_id, k))
        n += cur.rowcount
    return n


# ── undo ───────────────────────────────────────────────────────────────────

def undo(db, batch, rows, user_name, reason):
    """Reverse a committed dataset batch (F.4). Refuses when anything the batch
    wrote has changed since (batch_undo_blocked); never overwrites a later change."""
    now = _now()
    later = db.execute("""SELECT b.id, b.committed_by, b.committed_at FROM main.import_batch_rows r
                          JOIN main.import_batches b ON b.id=r.batch_id
                          WHERE b.status='committed' AND b.committed_at > ? AND b.dataset_id=? AND r.record_key IN
                          (SELECT record_key FROM main.import_batch_rows WHERE batch_id=? AND entity LIKE 'ds_record%')
                          AND r.entity LIKE 'ds_record%' LIMIT 1""",
                       (batch['committed_at'], batch['dataset_id'], batch['id'])).fetchone()
    if later:
        raise ApiError('batch_undo_blocked', f"Batch {later['id']} (by {later['committed_by']} at "
                       f"{later['committed_at']}) changed the same records later; undo that batch first",
                       status=409, blocking_batch=later['id'])
    for r in rows:
        if not r['entity'].startswith('ds_record'):
            continue
        after = json.loads(r['after_json'] or '{}')
        cur = db.execute('SELECT * FROM main.ds_records WHERE id=?', (after.get('id'),)).fetchone()
        ok = cur is not None
        if ok and r['entity'] == 'ds_record' and r['outcome'] == 'deactivated':
            ok = cur['deactivated_at'] == after['deactivated_at']
        elif ok and r['entity'] == 'ds_record':
            ok = cur['row_hash'] == after['row_hash'] and not cur['deactivated_at']
        elif ok:
            ok = cur['missing_since'] == after['missing_since']
        if not ok:
            raise ApiError('batch_undo_blocked', f"Record {r['record_key']} changed after this batch "
                           '(a later edit, deactivation or import); undo is refused', status=409,
                           record_key=r['record_key'])
    for r in rows:
        if not r['entity'].startswith('ds_record'):
            continue
        after = json.loads(r['after_json'] or '{}')
        before = json.loads(r['before_json'] or 'null')
        rid = after['id']
        if r['outcome'] == 'new':
            db.execute('UPDATE main.ds_records SET deactivated_at=?, deactivated_by=?, deactivated_reason=? WHERE id=?',
                       (now, user_name, f"undo {r['batch_id']}", rid))
        elif r['outcome'] in ('updated', 'reactivated'):
            db.execute('UPDATE main.ds_records SET row_hash=?, data_json=?, event_date=?, period_key=?, emp_id=?, '
                       'cp_id=?, status=?, missing_since=?, deactivated_at=?, deactivated_by=?, deactivated_reason=? '
                       'WHERE id=?',
                       (before['row_hash'], before['data_json'], before['event_date'], before['period_key'],
                        before['emp_id'], before['cp_id'], before['status'], before['missing_since'],
                        before['deactivated_at'], before['deactivated_by'], before['deactivated_reason'], rid))
            db.execute('DELETE FROM main.ds_record_history WHERE record_id=? AND batch_id=?', (rid, r['batch_id']))
        elif r['outcome'] in ('missing', 'flag_cleared'):
            db.execute('UPDATE main.ds_records SET missing_since=? WHERE id=?', (before['missing_since'], rid))
        elif r['outcome'] == 'deactivated':
            db.execute('UPDATE main.ds_records SET deactivated_at=NULL, deactivated_by=NULL, deactivated_reason=NULL '
                       'WHERE id=?', (rid,))


def simulate_counts(existing, entries, keys):
    """Counts per (emp, CP, month) after this batch, computed in memory for the
    preview's "Effect on results" (no write transaction; C.10 E1)."""
    state = {k: (ex['emp_id'], ex['cp_id'], ex['period_key'], ex['status'], not ex['deactivated_at'], ex['event_date'])
             for k, ex in existing.items()}
    for e in entries:
        o, k = e['outcome'], e.get('key')
        if o in ('new', 'updated', 'reactivated'):
            state[k] = (e['emp_id'], e['cp_id'], e['period_key'], e['status'], True, e['event_date'])
        elif o == 'deactivated' and k in state:
            st = state[k]
            state[k] = (st[0], st[1], st[2], st[3], False, st[5])
    out = {}
    for emp, cp, pkey, status, active, day in state.values():
        key = (emp, cp, pkey)
        if key in keys and active and status in ('C', 'NC'):
            t, c, last = out.get(key, (0, 0, None))
            out[key] = (t + 1, c + (status == 'C'), max(last or '', day or '') or None)
    return out
