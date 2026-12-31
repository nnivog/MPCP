"""Master data upload on the import engine (MPCP_DATA_MANAGEMENT_PLAN.md B, C.6, F.1, C.10 E16, E20, E27).

One spec per master type says which columns map to which fields, which value is
the business key, how references are checked and how an inserted row is undone.
The engine (import_engine) owns the batch: TTL, the committing marker, the
stale check and history. Rules (B.2):
  * keys are trimmed and compared case-insensitively; a key that matches only a
    deleted row is rejected ("deleted, restore first");
  * a blank cell keeps the stored value, #CLEAR clears an optional field;
  * an unknown reference (manager, MP, owner, lookup value) rejects the row;
  * a key twice in one file rejects both rows (the rest commits);
  * a sensitive change to an item in use needs a tick and a reason (B.3);
  * only changed items get a version snapshot; nothing is ever deleted.
Department masters live in the department DB; departments and lookups in master.db.
"""
import csv
import datetime
import json
import os
import random
import string
import uuid

from database import core
from services import assignment_service as asg
from services import audit_service
from services import dataset_rules as R
from services import import_engine as engine
from services import relation_import as REL
from services import scoring_service as score
from services.errors import ApiError
from services.import_readers import ReadError, open_rows

CLEAR = '#CLEAR'
EMP_TEMPLATE_EXAMPLES = {('EMP000001', 'John Doe'), ('EMP000002', 'Jane Smith')}
LOOKUP_CATEGORIES = ('unit', 'frequency', 'cp_source', 'location_type', 'emp_level')

# column: (field, kind, required_on_insert, aliases)
SPECS = {
    'employees': {'table': 'employees', 'key': ('Emp_Code', 'emp_code', ('code',)), 'deleted': 'deleted_at',
                  'cols': [('Name', 'name', 'text', True, ('full name',)),
                           ('Role', 'role', 'text', False, ('designation',)),
                           ('Level', 'level', 'lookup:emp_level', False, ()),
                           ('Department', 'dept', 'text', False, ('dept',)),
                           ('Manager_Code', 'manager_id', 'ref:employees', False, ('manager code',)),
                           ('Email', 'email', 'text', False, ('email address',))],
                  'defaults': {'role': '', 'level': '3', 'dept': 'Ops', 'email': '', 'photo': ''},
                  'audit': 'EMP_IMPORT', 'undo': ('deleted_at', 'now')},
    'locations': {'table': 'locations', 'key': ('Code', 'code', ()), 'cols': [
        ('Name', 'name', 'text', True, ()), ('Type', 'type', 'lookup:location_type', True, ()),
        ('Address', 'address', 'text', False, ()), ('Active', 'active', 'bool', False, ())],
        'defaults': {'address': '', 'dept': 'Ops', 'active': '1'}, 'audit': 'LOCATION_IMPORT', 'undo': ('active', '0')},
    'sectors': {'table': 'sectors', 'key': ('Code', 'code', ()), 'cols': [
        ('Name', 'name', 'text', True, ()), ('Description', 'description', 'text', False, ()),
        ('Color', 'color', 'text', False, ()), ('Sort_Order', 'sort_order', 'int', False, ())],
        'defaults': {'description': '', 'color': '#475569', 'sort_order': '0'}, 'audit': 'SECTOR_IMPORT',
        'undo': None},
    'roles': {'table': 'roles', 'key': ('Code', 'code', ()), 'cols': [
        ('Name', 'name', 'text', True, ()), ('Description', 'description', 'text', False, ()),
        ('Color', 'color', 'text', False, ()), ('Status', 'status', 'status', False, ())],
        'defaults': {'description': '', 'color': '#1d4ed8', 'status': 'active'}, 'audit': 'ROLE_IMPORT',
        'undo': ('status', 'inactive')},
    'mps': {'table': 'mps', 'key': ('Ref', 'ref', ('mp ref', 'mp_ref')), 'deleted': 'deleted_at', 'cols': [
        ('Title', 'title', 'text', True, ('managing point',)), ('Target', 'target', 'text', False, ('sla',)),
        ('Frequency', 'freq', 'lookup:frequency', False, ('freq',)),
        ('KPI_Total', 'kpi_total', 'int', False, ('total',)), ('KPI_C', 'kpi_c', 'int', False, ('compliant', 'c')),
        ('KPI_NC', 'kpi_nc', 'int', False, ('non_compliant', 'nc')), ('Status', 'status', 'status', False, ())],
        'owners': ('Owner_Codes', ('owners', 'employee codes')),
        'defaults': {'target': '', 'freq': 'Monthly', 'kpi_total': '0', 'kpi_c': '0', 'kpi_nc': '0', 'status': 'active'},
        'audit': 'MP_IMPORT', 'undo': ('deleted_at', 'now'), 'versions': 'mp'},
    'cps': {'table': 'cps', 'key': ('Ref', 'ref', ('cp ref',)), 'deleted': 'deleted_at', 'cols': [
        ('Title', 'title', 'text', True, ('checking point',)), ('Target', 'target', 'text', False, ('sla',)),
        ('Frequency', 'freq', 'lookup:frequency', False, ('freq',)),
        ('Source', 'source', 'lookup:cp_source', False, ('report source',)),
        ('MP_Ref', 'mp_id', 'ref:mps', False, ('mp ref',)), ('Status', 'status', 'status', False, ()),
        ('Direction', 'direction', 'choice:higher_better|lower_better|range', True, ('better',)),
        ('Target_Val', 'target_val', 'num', False, ('target value',)),
        ('Min_Val', 'min_val', 'num', False, ('minimum',)),
        ('Max_Val', 'max_val', 'num', False, ('maximum',)),
        ('Unit', 'unit', 'text', False, ('uom',)),
        ('Tolerance_Pct', 'tolerance_pct', 'num', True, ('tolerance',)),
        ('Weight', 'weight', 'num', False, ()),
        ('Metric_Type', 'metric_type', 'choice:percentage|count|duration|ratio', False, ('metric',))],
        'owners': ('Owner_Codes', ('owners',)),
        'defaults': {'target': '', 'freq': 'Daily', 'source': '', 'mp_id': '', 'status': 'active'},
        'audit': 'CP_IMPORT', 'undo': ('deleted_at', 'now'), 'versions': 'cp'},
    'departments': {'table': 'departments', 'master': True, 'key': ('Code', 'code', ()), 'cols': [
        ('Name', 'name', 'text', True, ()), ('Active', 'active', 'bool', False, ())],
        'defaults': {'active': '1'}, 'audit': 'DEPARTMENT_IMPORT', 'undo': ('active', '0')},
    'lookups': {'table': 'masters', 'master': True, 'key': ('Value', 'value', ()), 'category': True, 'cols': [
        ('Label', 'label', 'text', False, ()), ('Sort_Order', 'sort_order', 'int', False, ()),
        ('Active', 'active', 'bool', False, ())],
        'defaults': {'label': '', 'sort_order': '0', 'active': '1'}, 'audit': 'LOOKUP_IMPORT', 'undo': ('active', '0')},
    # DM-2 relationship uploads (services/relation_import.py)
    'ownership': {'table': 'assignments', 'relation': True, 'key': ('Item_Ref', 'item_ref', ('item ref', 'ref')),
                  'cols': [('Item_Type', 'item_type', 'text', True, ('type',)),
                           ('Emp_Code', 'emp_code', 'text', True, ('employee code',)),
                           ('Action', 'action', 'text', False, ()), ('Valid_From', 'valid_from', 'text', False, ()),
                           ('Primary', 'primary', 'text', False, ())],
                  'defaults': {}, 'audit': 'OWNERSHIP_IMPORT', 'undo': 'relation'},
    'emp_links': {'table': 'emp_links', 'relation': True, 'key': ('Emp_Code', 'emp_code', ('code',)),
                  'cols': [('Link_Type', 'link_type', 'text', True, ('type',)), ('Code', 'code', 'text', True, ()),
                           ('Action', 'action', 'text', False, ()), ('Primary', 'primary', 'text', False, ())],
                  'defaults': {}, 'audit': 'EMP_LINK_IMPORT', 'undo': 'relation'},
}
MASTER_KINDS = tuple(SPECS)
SENSITIVE = {'cps': ('target', 'mp_id'), 'mps': ('target',), 'employees': ('manager_id',)}


def next_emp_code(db):
    """Next free auto code. The suffix is compared as a number, so EMP-1000 follows
    EMP-999; a text MAX would stay at EMP-999 and repeat it forever."""
    nums = [int(c.split('-', 1)[1]) for (c,) in
            db.execute("SELECT emp_code FROM main.employees WHERE emp_code LIKE 'EMP-%'")
            if c.split('-', 1)[1].isdigit()]
    return f'EMP-{max(nums) + 1 if nums else 1:03d}'


def is_master_kind(kind):
    return kind in SPECS


def capability_for(kind):
    return 'masters.manage' if SPECS[kind].get('master') else 'masters.import'


def _uid():
    return ''.join(random.choices(string.ascii_lowercase + string.digits, k=8))


def _now():
    return datetime.datetime.now().isoformat(timespec='seconds')


# ── reading ────────────────────────────────────────────────────────────────

def _columns(kind):
    sp = SPECS[kind]
    cols = [(sp['key'][0], sp['key'][2])]
    if sp.get('category'):
        cols.insert(0, ('Category', ()))
    cols += [(c[0], c[4]) for c in sp['cols']]
    if sp.get('owners'):
        cols.append(sp['owners'])
    return cols


def headers(kind):
    return [c[0] for c in _columns(kind)]


def _map_header(kind, header):
    """Column name (or an old-template alias) -> position; case-insensitive."""
    low = [str(h or '').strip().lower() for h in header]
    out = {}
    for name, aliases in _columns(kind):
        for a in (name.lower(),) + tuple(aliases):
            if a in low:
                out[name] = low.index(a)
                break
    return out


def read(kind, path):
    """Rows as {column: canonical text or None} plus the file row number."""
    try:
        rows = open_rows(path)
    except ReadError as e:
        raise ApiError(e.code, e.message, status=413 if e.code == 'file_too_large' else 400, fix=e.fix, **e.details)
    idx = _map_header(kind, rows.header)
    keyname = SPECS[kind]['key'][0]
    if keyname not in idx and not (kind == 'employees' and 'Name' in idx):
        for _ in rows.rows:
            pass
        raise ApiError('structure_changed', f'The file has no {keyname} column', status=422, missing=[keyname],
                       found=rows.header)
    out = []
    for n, values in rows.rows:
        rec = {}
        for col, i in idx.items():
            v = values[i] if i < len(values) else None
            v = R.canon(v)
            rec[col] = v if v != '' else None
        if any(v is not None for v in rec.values()):
            out.append((n, rec))
    return out


# ── classification ─────────────────────────────────────────────────────────

class Ctx:
    """Reference maps loaded once (C.10 E1)."""

    def __init__(self, db, mdb, kind):
        self.kind = kind
        sp = SPECS[kind]
        tdb = mdb if sp.get('master') else db
        self.rows = {}
        for r in tdb.execute(f"SELECT * FROM main.{sp['table']}"):
            r = dict(r)
            k = self.key_of_row(r)
            if k in self.rows and not self.rows[k].get('deleted_at'):
                continue
            self.rows[k] = r
        self.lookups = {}
        for c, v in mdb.execute('SELECT category, value FROM main.masters WHERE COALESCE(active,1)=1'):
            self.lookups.setdefault(c, set()).add(str(v).upper())
        self.emps = {}
        self.mps = {}
        if not sp.get('master'):
            for r in db.execute('SELECT id, emp_code FROM main.employees WHERE deleted_at IS NULL AND emp_code IS NOT NULL'):
                self.emps[r[1].upper()] = r[0]
            for r in db.execute('SELECT id, ref FROM main.mps WHERE deleted_at IS NULL'):
                self.mps[r[1].upper()] = r[0]
        self.used = set()
        if kind in ('employees', 'cps', 'mps'):
            col = {'employees': 'emp_id', 'cps': 'cp_id', 'mps': 'mp_id'}[kind]
            self.used = {r[0] for r in db.execute(f'SELECT DISTINCT {col} FROM main.perf WHERE {col} IS NOT NULL')}
            if kind != 'mps':
                self.used |= {r[0] for r in db.execute(f'SELECT DISTINCT {col} FROM main.ds_records')}

    def key_of_row(self, r):
        sp = SPECS[self.kind]
        k = str(r[sp['key'][1]] or '').strip().upper()
        return f"{str(r['category']).upper()}|{k}" if sp.get('category') else k


def _key_of(kind, rec):
    sp = SPECS[kind]
    k = (rec.get(sp['key'][0]) or '').strip().upper()
    if sp.get('category'):
        return f"{(rec.get('Category') or '').strip().upper()}|{k}"
    return k


def _value(kind, col_kind, raw, ctx, file_keys):
    """raw cell text -> (stored value, error). raw None never reaches here."""
    if raw.upper() == CLEAR:
        return ('' if col_kind in ('text', 'ref:employees', 'ref:mps') else None), \
               (None if col_kind in ('text', 'ref:employees', 'ref:mps') else f'{CLEAR} is not allowed here')
    if col_kind == 'text':
        return raw, None
    if col_kind == 'int':
        try:
            return str(int(float(raw))), None
        except ValueError:
            return None, f"must be a number, got '{raw}'"
    if col_kind == 'num':
        try:
            return str(float(raw)), None
        except ValueError:
            return None, f"must be a number, got '{raw}'"
    if col_kind.startswith('choice:'):
        allowed = col_kind.split(':', 1)[1].split('|')
        v = raw.strip().lower().replace(' ', '_')
        return (v, None) if v in allowed else (None, f"must be one of {', '.join(allowed)}, got '{raw}'")
    if col_kind == 'bool':
        v = raw.strip().upper()
        if v in ('1', 'Y', 'YES', 'TRUE', 'ACTIVE'):
            return '1', None
        if v in ('0', 'N', 'NO', 'FALSE', 'INACTIVE'):
            return '0', None
        return None, f"must be Y or N, got '{raw}'"
    if col_kind == 'status':
        v = raw.strip().lower()
        return (v, None) if v in ('active', 'inactive') else (None, f"must be active or inactive, got '{raw}'")
    if col_kind.startswith('lookup:'):
        cat = col_kind.split(':', 1)[1]
        if raw.upper() not in ctx.lookups.get(cat, set()):
            return None, f"'{raw}' is not in the {cat} list"
        return raw, None
    if col_kind == 'ref:employees':
        if raw.upper() in ctx.emps or raw.upper() in file_keys:
            return ('@' + raw.upper()), None   # resolved to an id at apply time (may be added in this file)
        return None, f'unknown manager code {raw}'
    if col_kind == 'ref:mps':
        if raw.upper() in ctx.mps:
            return ctx.mps[raw.upper()], None
        return None, f'unknown MP_Ref {raw} (the CP keeps its MP)'
    return raw, None


def classify(db, mdb, kind, rows, owners_mode='add', decisions=None, legacy=False):
    """Outcome per row: new, updated, unchanged (skipped), duplicate, rejected."""
    sp = SPECS[kind]
    if sp.get('relation'):
        counts_by_key = {}
        for _, rec in rows:
            k = REL.key_of(kind, rec)
            counts_by_key[k] = counts_by_key.get(k, 0) + 1
        return REL.classify(db, kind, rows, counts_by_key)
    ctx = Ctx(db, mdb, kind)
    decisions = decisions or {}
    keys = {}
    for n, rec in rows:
        keys.setdefault(_key_of(kind, rec), []).append(n)
    file_keys = set(keys)
    entries, counts = [], {}

    def add(e):
        entries.append(e)
        counts[e['outcome']] = counts.get(e['outcome'], 0) + 1

    for n, rec in rows:
        key = _key_of(kind, rec)
        base = {'row_no': n, 'key': key, 'values': rec}
        name = rec.get('Name')
        if kind == 'employees' and ((rec.get('Emp_Code') or ''), name or '') in EMP_TEMPLATE_EXAMPLES:
            add(dict(base, outcome='skipped', reason='template example row'))
            continue
        if kind == 'employees' and name and name.startswith('←'):
            continue
        if not key or key.endswith('|') or (kind == 'employees' and not rec.get('Emp_Code') and not name):
            if not key and kind == 'employees' and name:
                pass   # a new employee without a code gets the next EMP-nnn at apply time
            else:
                add(dict(base, outcome='rejected', reason=f"{sp['key'][0]} is required"))
                continue
        if key and len(keys.get(key, [])) > 1:
            add(dict(base, outcome='duplicate', reason=f"key also on rows {', '.join(str(x) for x in keys[key] if x != n)}"))
            continue
        if sp.get('category') and (rec.get('Category') or '').lower() not in LOOKUP_CATEGORIES:
            add(dict(base, outcome='rejected', reason=f"Category must be one of {', '.join(LOOKUP_CATEGORIES)}"))
            continue
        ex = ctx.rows.get(key) if key else None
        if ex and sp.get('deleted') and ex.get(sp['deleted']):
            add(dict(base, outcome='rejected', reason='deleted, restore first', existing=ex))
            continue
        errors, new = [], {}
        for col, field, ck, required, _ in sp['cols']:
            raw = rec.get(col)
            if raw is None:
                if not ex and required:
                    errors.append(f'{col} is required')
                continue
            v, err = _value(kind, ck, raw, ctx, file_keys)
            if err:
                errors.append(f'{col} {err}' if not err.startswith('unknown') else err)
            elif v is not None:
                if v == '' and required:
                    errors.append(f'{col} cannot be cleared')
                else:
                    new[field] = v
        owner_ids = None
        if sp.get('owners') and rec.get(sp['owners'][0]) is not None:
            raw = rec[sp['owners'][0]]
            codes = [] if raw.upper() == CLEAR else [c.strip().upper() for c in raw.split(',') if c.strip()]
            unknown = [c for c in codes if c not in ctx.emps]
            if unknown:
                errors.append(f"unknown owner code(s) {', '.join(unknown)}; row not imported")
            owner_ids = sorted(ctx.emps[c] for c in codes if c in ctx.emps)
        if errors:
            add(dict(base, outcome='rejected', reason='; '.join(errors)))
            continue
        if not ex:
            add(dict(base, outcome='new', fields=new, owners=owner_ids))
            continue
        changes = {}
        for f, v in new.items():
            old = ex.get(f)
            if v.startswith('@') and f == 'manager_id':
                target = ctx.emps.get(v[1:])
                if target == old:
                    continue
            if str(old if old is not None else '') != v:
                changes[f] = (old, v)
        owner_change = None
        if owner_ids is not None:
            cur = {r[0] for r in db.execute(f"SELECT emp_id FROM main.{kind[:-1]}_owners WHERE {kind[:-1]}_id=?",
                                            (ex['id'],))}
            target = set(owner_ids) if owners_mode == 'replace' else cur | set(owner_ids)
            if target != cur:
                owner_change = (sorted(cur), sorted(target))
        if not changes and not owner_change:
            add(dict(base, outcome='unchanged', existing=ex))
            continue
        sensitive = []
        if ex.get('id') in ctx.used:
            sensitive = [f for f in SENSITIVE.get(kind, ()) if f in changes]
            if changes.get('status', (None, ''))[1] == 'inactive' or changes.get('active', (None, ''))[1] == '0':
                sensitive.append('deactivate')
        e = dict(base, outcome='updated', fields=new, changes=changes, owner_change=owner_change, existing=ex)
        if sensitive:
            e['sensitive'] = sensitive
            d = decisions.get(key)
            if legacy:
                e.update(outcome='rejected', reason=f"sensitive change to an item in use ({', '.join(sensitive)}): "
                                                    'use Data Manager > Master Upload, which asks for a reason')
            elif not d:
                e['needs_decision'] = True
        add(e)
    return entries, counts


# ── preview / commit / undo ────────────────────────────────────────────────

def _store(path, kind, rows):
    cols = headers(kind)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', newline='', encoding='utf-8') as f:
        w = csv.writer(f)
        w.writerow(['_row_no'] + cols)
        for n, rec in rows:
            w.writerow([n] + [('' if rec.get(c) is None else rec[c]) for c in cols])


def _load(path, kind):
    with open(path, newline='', encoding='utf-8') as f:
        rd = csv.reader(f)
        hdr = next(rd)[1:]
        return [(int(r[0]), {c: (v if v != '' else None) for c, v in zip(hdr, r[1:])}) for r in rd]


def _sensitive_decisions(bdb, batch_id):
    return {r[0]: r[1] for r in bdb.execute("SELECT record_key, reason FROM main.import_decisions WHERE batch_id=? "
                                            "AND kind='sensitive' AND value_json='true'", (batch_id,))}


def _counts(entries, counts):
    c = {k: counts.get(k, 0) for k in ('new', 'updated', 'unchanged', 'skipped', 'rejected', 'duplicate')}
    c['file_rows'] = sum(c.values())
    c['needs_decision'] = sum(1 for e in entries if e.get('needs_decision'))
    return c


def _store_rows(bdb, batch_id, entries):
    bdb.execute('DELETE FROM main.import_batch_rows WHERE batch_id=?', (batch_id,))
    for e in entries:
        if e['outcome'] == 'unchanged':
            continue
        info = {'changes': {k: list(v) for k, v in (e.get('changes') or {}).items()},
                'owner_change': e.get('owner_change'), 'sensitive': e.get('sensitive', [])}
        bdb.execute('INSERT INTO main.import_batch_rows(batch_id,row_no,entity,record_key,outcome,reason,before_json,'
                    'after_json) VALUES(?,?,?,?,?,?,?,?)',
                    (batch_id, e['row_no'], 'file_row', e['key'], e['outcome'], e.get('reason', ''),
                     json.dumps(info, default=str), json.dumps(e.get('values'), default=str)))


def preview(db, mdb, cfg, user, kind, upload_path, file_name, owners_mode='add', legacy=False,
            with_entries=False):
    if owners_mode not in ('add', 'replace'):
        raise ApiError('bad_request', "owners must be 'add' or 'replace'")
    rows = read(kind, upload_path)
    bdb = mdb if SPECS[kind].get('master') else db
    entries, counts = classify(db, mdb, kind, rows, owners_mode, legacy=legacy)
    batch_id = 'm' + uuid.uuid4().hex[:15]
    stored = os.path.join(engine.batch_dir(cfg.DATA_DIR, batch_id), 'source.mapped.csv')
    _store(stored, kind, rows)
    import hashlib
    with open(upload_path, 'rb') as f:
        sha = hashlib.sha256(f.read()).hexdigest()
    counts_d = _counts(entries, counts)
    now = datetime.datetime.now()
    ttl = int(os.environ.get('MPCP_PREVIEW_TTL_HOURS', '24') or 24)
    with core.immediate(bdb):
        bdb.execute('INSERT INTO main.import_batches(id,kind,file_name,file_sha256,file_size,stored_path,mode,status,'
                    'counts_json,created_by,created_at,expires_at,outcome_digest,result_json) '
                    'VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                    (batch_id, kind, file_name, sha, os.path.getsize(upload_path), stored, 'owners_' + owners_mode,
                     'previewed', json.dumps(counts_d), user.get('username', ''), now.isoformat(timespec='seconds'),
                     (now + datetime.timedelta(hours=ttl)).isoformat(timespec='seconds'), _digest(entries),
                     json.dumps({'summary': {'file_findings': []}})))
        _store_rows(bdb, batch_id, entries)
    b = engine.get_batch(bdb, batch_id)
    return (b, entries) if with_entries else b


def _digest(entries):
    return engine.DS.digest([{'row_no': e['row_no'], 'key': e['key'], 'outcome': e['outcome']} for e in entries])


def commit(db, mdb, cfg, user, batch_id, master_path=None, legacy=False):
    """Same lifecycle as a dataset commit: CAS to committing, re-check before the
    write transaction, stale check, one transaction with the audit row last."""
    b = engine._batch_row(db if not _in_master(mdb, batch_id) else mdb, batch_id)
    kind = b['kind']
    bdb = mdb if SPECS[kind].get('master') else db
    if b['status'] == 'committed':
        return dict(engine.get_batch(bdb, batch_id), replayed=True)
    if b['status'] == 'committing':
        raise engine.import_running_error(dict(b))
    if b['status'] == 'previewed' and b['expires_at'] < _now():
        raise ApiError('batch_expired', 'This preview expired (24 h); upload the file again', status=410)
    if b['status'] not in engine.COMMITTABLE:
        raise ApiError('batch_not_committable', f"Batch is {b['status']}", status=409, status_now=b['status'])
    if not engine._cas_committing(bdb, batch_id):
        raise engine.import_running_error(dict(engine._batch_row(bdb, batch_id)))
    try:
        rows = _load(b['stored_path'], kind)
        owners_mode = (b['mode'] or 'owners_add').split('_', 1)[1]
        decisions = _sensitive_decisions(bdb, batch_id)
        entries, counts = classify(db, mdb, kind, rows, owners_mode, decisions, legacy=legacy)
        if _digest(entries) != b['outcome_digest']:
            raise ApiError('preview_stale', 'Changed since your preview: the stored masters. Preview again.',
                           status=409, changed=['the stored masters'])
        open_ = [e['key'] for e in entries if e.get('needs_decision')]
        if open_:
            raise ApiError('decisions_required', f"{len(open_)} sensitive change(s) need a tick and a reason",
                           status=409, decisions=open_[:50])
        counts_d = _counts(entries, counts)
        if master_path and bdb is db:
            core.attach(db, master_path, 'master')
        with core.immediate(bdb):
            written = _apply(db, mdb, kind, batch_id, entries, decisions, user.get('username', ''))
            if kind == 'cps':
                assert_weights(db, written)   # raises, and the transaction rolls back
            for row_no, key, outcome, before, after in written:
                bdb.execute('INSERT INTO main.import_batch_rows(batch_id,row_no,entity,record_key,outcome,reason,'
                            'before_json,after_json) VALUES(?,?,?,?,?,?,?,?)',
                            (batch_id, row_no, f'master:{SPECS[kind]["table"]}', key, outcome, '',
                             json.dumps(before, default=str) if before is not None else None,
                             json.dumps(after, default=str)))
            res = {'summary': {'file_findings': []}, 'commit': {'counts': counts_d}}
            bdb.execute("UPDATE main.import_batches SET status='committed', counts_json=?, result_json=?, "
                        "committed_by=?, committed_at=?, committing_pid=NULL, committing_host=NULL WHERE id=?",
                        (json.dumps(counts_d), json.dumps(res), user.get('username', ''), _now(), batch_id))
            audit_service.log_audit(SPECS[kind]['audit'], kind, 'batch',
                                    f"{batch_id}: {counts_d['new']} added, {counts_d['updated']} updated, "
                                    f"{counts_d['unchanged']} unchanged, {counts_d['rejected'] + counts_d['duplicate']} "
                                    'rejected', conn=_audit_conn(bdb, mdb, master_path),
                                    entity='import_batch', new=counts_d)
    except BaseException as e:
        code = getattr(e, 'code', None)
        engine._release(bdb, batch_id, b['status'] if code in ('preview_stale', 'decisions_required') else 'failed',
                        None if code in ('preview_stale', 'decisions_required') else (getattr(e, 'detail', None) or str(e))[:200])
        raise
    return engine.get_batch(bdb, batch_id)


def assert_weights(db, written):
    """Refuse a CP import that would leave a managing point's weights off 100.

    Every CP row is validated on its own, but a weight is an invariant *across*
    the rows of one MP (scoring policy 3.4, OD-S3 a): a file can be correct row
    by row and still leave an MP that produces no score at all. `resolve_weights`
    refuses to half-guess the split, so the failure is visible — but it is
    visible *after* the import, on a screen, to whoever looks.

    Checked after the rows are applied and inside their transaction, so what is
    read is what the MP would really hold. Simulating it instead would be a
    second copy of `_apply`'s rules, and the two would drift.
    """
    ids = [w[4]['id'] for w in written if w[4] and w[4].get('id')]
    if not ids:
        return
    # both sides of a move: the MP a CP now sits under, and the one it left,
    # which may be a weight short because of this very file
    mps = {(w[3] or {}).get('mp_id') for w in written}
    mps |= {r[0] for r in db.execute(
        'SELECT DISTINCT mp_id FROM main.cps WHERE id IN (%s)' % ','.join('?' * len(ids)), ids)}
    bad = []
    for mp_id in sorted(m for m in mps if m):
        cps = [{'id': r['id'], 'ref': r['ref'], 'weight': r['weight']} for r in db.execute(
            'SELECT id, ref, weight FROM main.cps WHERE mp_id=? AND deleted_at IS NULL', (mp_id,))]
        if not cps:
            continue
        try:
            score.check_weights(cps)
        except score.PolicyError as e:
            row = db.execute('SELECT ref FROM main.mps WHERE id=?', (mp_id,)).fetchone()
            bad.append({'mp_ref': row[0] if row else mp_id, 'problem': str(e),
                        'cps': {c['ref']: c['weight'] for c in cps}})
    if bad:
        raise ApiError(
            'weights_invalid',
            f'This file would leave {len(bad)} managing point(s) unscoreable: '
            + '; '.join(f"{b['mp_ref']} — {b['problem']}" for b in bad)
            + '. A weight is a rule about all the CPs under one managing point, so the whole '
              'import is refused rather than half of it applied (scoring policy 3.4).',
            managing_points=bad)


def _in_master(mdb, batch_id):
    try:
        return mdb.execute('SELECT 1 FROM main.import_batches WHERE id=?', (batch_id,)).fetchone() is not None
    except Exception:
        return False


def _resolve_refs(db, fields, code_to_id):
    out = dict(fields)
    if str(out.get('manager_id', '')).startswith('@'):
        out['manager_id'] = code_to_id.get(out['manager_id'][1:])
    elif out.get('manager_id') == '':
        out['manager_id'] = None
    return out


def _apply(db, mdb, kind, batch_id, entries, decisions, user_name):
    sp = SPECS[kind]
    if sp.get('relation'):
        return REL.apply(db, kind, entries)
    tdb = mdb if sp.get('master') else db
    table = sp['table']
    keyfield = sp['key'][1]
    written = []
    code_to_id = {}
    if kind == 'employees':
        code_to_id = {r[1].upper(): r[0] for r in db.execute(
            'SELECT id, emp_code FROM main.employees WHERE deleted_at IS NULL AND emp_code IS NOT NULL')}
    # inserts first, so a manager or MP added in the same file resolves
    pending_mgr = []
    for e in entries:
        if e['outcome'] != 'new':
            continue
        vals = dict(sp['defaults'])
        vals.update(e['fields'])
        rid = _uid()
        key_value = (e['values'].get(sp['key'][0]) or '').strip()
        if kind == 'employees' and not key_value:
            key_value = next_emp_code(db)
        mgr = vals.pop('manager_id', None)
        row = {'id': rid, keyfield: key_value, **vals}
        if sp.get('category'):
            row['category'] = (e['values'].get('Category') or '').lower()
        if kind == 'departments':
            row['created_at'] = _now()
        cols = list(row)
        tdb.execute(f"INSERT INTO main.{table}({','.join(cols)}) VALUES({','.join('?' * len(cols))})",
                    [row[c] for c in cols])
        if kind == 'employees':
            code_to_id[key_value.upper()] = rid
            if mgr:
                pending_mgr.append((rid, mgr))
        if e.get('owners'):
            _set_owners(db, kind, rid, e['owners'])
        if sp.get('versions'):
            asg.snapshot(db, sp['versions'], rid, user_name, f'import {batch_id}')
        written.append((e['row_no'], e['key'] or key_value.upper(), 'new', None, {'id': rid, **row}))
    for rid, mgr in pending_mgr:
        tid = code_to_id.get(mgr[1:]) if mgr.startswith('@') else None
        db.execute('UPDATE main.employees SET manager_id=? WHERE id=?', (tid, rid))
    for e in entries:
        if e['outcome'] != 'updated':
            continue
        ex = e['existing']
        fields = _resolve_refs(db, {f: v[1] for f, v in e['changes'].items()}, code_to_id)
        before = {f: ex.get(f) for f in fields}
        if fields:
            sets = ','.join(f'{f}=?' for f in fields)
            tdb.execute(f'UPDATE main.{table} SET {sets} WHERE id=?', (*fields.values(), ex['id']))
        own_before = None
        if e.get('owner_change'):
            own_before = e['owner_change'][0]
            _set_owners(db, kind, ex['id'], e['owner_change'][1])
        if sp.get('versions'):
            reason = f'import {batch_id}' + (f": {decisions[e['key']]}" if decisions.get(e['key']) else '')
            asg.snapshot(db, sp['versions'], ex['id'], user_name, reason, before=ex)
        after = {'id': ex['id'], **fields}
        if e.get('owner_change'):
            after['owners'] = e['owner_change'][1]
            before['owners'] = own_before
        written.append((e['row_no'], e['key'], 'updated', dict(before, id=ex['id']), after))
    if kind in ('mps', 'cps'):
        asg.reconcile(db)   # the after_request reconcile then finds nothing to change (B.2 rule 6)
    return written


IN_USE = {   # E27: the same references the UI soft delete respects
    'employees': ['SELECT 1 FROM main.perf WHERE emp_id=?', 'SELECT 1 FROM main.ds_records WHERE emp_id=?',
                  "SELECT 1 FROM main.cp_assignments WHERE emp_id=?", "SELECT 1 FROM main.mp_assignments WHERE emp_id=?"],
    'cps': ['SELECT 1 FROM main.perf WHERE cp_id=?', 'SELECT 1 FROM main.ds_records WHERE cp_id=?',
            'SELECT 1 FROM main.ds_cp_links WHERE cp_id=?'],
    'mps': ['SELECT 1 FROM main.perf WHERE mp_id=?', 'SELECT 1 FROM main.cps WHERE mp_id=? AND deleted_at IS NULL'],
}


def _in_use(db, kind, item_id):
    return any(db.execute(q + ' LIMIT 1', (item_id,)).fetchone() for q in IN_USE.get(kind, []))


class _MasterAsMain:
    """log_audit(conn=...) writes master.audit_log through an attached master DB. A
    departments/lookups batch already runs on master.db, where the table is main.audit_log."""

    def __init__(self, conn):
        self.conn = conn

    def execute(self, sql, params=()):
        return self.conn.execute(sql.replace('master.audit_log', 'main.audit_log'), params)


def _audit_conn(bdb, mdb, master_path):
    if bdb is mdb:
        return _MasterAsMain(mdb)
    return bdb if master_path else None


def _set_owners(db, kind, item_id, emp_ids):
    """Owners live in the legacy tables reconcile() reads: {kind}_owners and emp_{kind}s (E20)."""
    k = kind[:-1]
    db.execute(f'DELETE FROM main.{k}_owners WHERE {k}_id=?', (item_id,))
    db.execute(f'DELETE FROM main.emp_{k}s WHERE {k}_id=?', (item_id,))
    for eid in emp_ids:
        db.execute(f'INSERT OR IGNORE INTO main.{k}_owners({k}_id, emp_id) VALUES(?,?)', (item_id, eid))


def undo(db, mdb, user, batch_id, reason, master_path=None):
    """Master undo (F.4): inserts deactivated by each table's flag (sector inserts
    cannot be undone), fields restored with a version snapshot, owners reverted.
    Refused when a later edit changed a row or an inserted row is now in use (E27)."""
    if not reason:
        raise ApiError('reason_required', 'A reason is required to undo a batch')
    bdb = mdb if _in_master(mdb, batch_id) else db
    b = engine._batch_row(bdb, batch_id)
    kind = b['kind']
    sp = SPECS[kind]
    tdb = mdb if sp.get('master') else db
    if b['status'] != 'committed':
        raise ApiError('batch_not_committable', f"Only a committed batch can be undone; this one is {b['status']}",
                       status=409, status_now=b['status'])
    rows = [r for r in bdb.execute('SELECT * FROM main.import_batch_rows WHERE batch_id=? AND entity LIKE ? ORDER BY id',
                                   (batch_id, 'master:%'))]
    if sp.get('relation'):
        if master_path:
            core.attach(db, master_path, 'master')
        with core.immediate(db):
            REL.undo(db, kind, rows)
            db.execute("UPDATE main.import_batches SET status='rolled_back', undone_by=?, undone_at=?, undo_reason=? "
                       "WHERE id=?", (user.get('username', ''), _now(), reason, batch_id))
            audit_service.log_audit('IMPORT_UNDO', 'import_batch', batch_id, f'Undo {kind}: {reason}',
                                    conn=_audit_conn(db, mdb, master_path), reason=reason)
        return engine.get_batch(db, batch_id)
    if sp['undo'] is None and any(r['outcome'] == 'new' for r in rows):
        raise ApiError('undo_not_supported', 'Sectors have no deactivation flag, so a batch that added sectors cannot '
                       'be undone; edit the sectors instead', status=409)
    for r in rows:
        after = json.loads(r['after_json'])
        cur = tdb.execute(f"SELECT * FROM main.{sp['table']} WHERE id=?", (after['id'],)).fetchone()
        if cur is None:
            raise ApiError('batch_undo_blocked', f"{r['record_key']} no longer exists", status=409)
        for f, v in after.items():
            if f in ('id', 'owners', 'created_at') or f not in cur.keys():
                continue
            if str(cur[f] if cur[f] is not None else '') != str(v if v is not None else ''):
                raise ApiError('batch_undo_blocked', f"{r['record_key']} was changed after this batch ({f}); "
                               'undo is refused', status=409, record_key=r['record_key'], field=f)
        if r['outcome'] == 'new' and _in_use(db, kind, after['id']):
                raise ApiError('batch_undo_blocked', f"{r['record_key']} added by this batch is now in use "
                               '(results or assignments); undo is refused', status=409, record_key=r['record_key'])
    if master_path and tdb is db:
        core.attach(db, master_path, 'master')
    with core.immediate(tdb):
        for r in rows:
            after = json.loads(r['after_json'])
            before = json.loads(r['before_json'] or 'null')
            if r['outcome'] == 'new':
                field, val = sp['undo']
                tdb.execute(f"UPDATE main.{sp['table']} SET {field}=? WHERE id=?",
                            (_now() if val == 'now' else val, after['id']))
                if kind == 'employees':
                    db.execute('UPDATE main.employees SET deleted_by=? WHERE id=?', (f'undo {batch_id}', after['id']))
            else:
                fields = {f: v for f, v in before.items() if f not in ('id', 'owners')}
                if fields:
                    sets = ','.join(f'{f}=?' for f in fields)
                    tdb.execute(f"UPDATE main.{sp['table']} SET {sets} WHERE id=?", (*fields.values(), after['id']))
                if 'owners' in before and before['owners'] is not None:
                    _set_owners(db, kind, after['id'], before['owners'])
                if sp.get('versions'):
                    asg.snapshot(db, sp['versions'], after['id'], user.get('username', ''), f'undo {batch_id}')
        if kind in ('mps', 'cps'):
            asg.reconcile(db)
        bdb.execute("UPDATE main.import_batches SET status='rolled_back', undone_by=?, undone_at=?, undo_reason=? "
                    "WHERE id=?", (user.get('username', ''), _now(), reason, batch_id))
        audit_service.log_audit('IMPORT_UNDO', 'import_batch', batch_id, f'Undo {kind}: {reason}',
                                conn=_audit_conn(bdb, mdb, master_path), reason=reason)
    return engine.get_batch(bdb, batch_id)


# ── templates (F.7.14) ─────────────────────────────────────────────────────

INSTRUCTIONS = [
    'Fill the Data sheet: headers in row 1, data from row 2. One row per item; the first column is the key.',
    'A key that already exists updates that item; a new key adds one. Nothing is ever deleted by an upload.',
    'A blank cell keeps the stored value. To clear an optional field, type #CLEAR.',
    'Values in list columns (Frequency, Type, Level, Source) must come from the Masters lists.',
    'Owner_Codes (MPs, CPs): employee codes separated by commas; added to the current owners unless you choose "Replace owners".',
    'Ownership: Item_Type CP or MP, Action add or remove, Valid_From back-dates an ownership (only earlier, never overlapping), Primary Y/N (one per item).',
    'Employee links: Link_Type Location, Sector or Role; Action add or remove; Primary Y/N for locations and sectors.',
    'Changes to an item that already has results (CP target or MP, deactivation, an employee\'s manager) ask for a tick and a reason.',
    'Upload in Data Manager > Master Upload, check the preview, then confirm. Import History can undo a batch.',
]
EXAMPLES = {
    'employees': ['EMP-101', 'Sita Sharma', 'Officer - Logistics', '3', 'Ops', 'EMP-001', 'sita@example.com'],
    'locations': ['BIR', 'Birgunj', 'Office', 'Birgunj, Parsa', 'Y'],
    'sectors': ['WhBAT', 'Warehouse Battery', '', '#475569', '10'],
    'roles': ['LOG-OFF', 'Logistics officer', '', '#1d4ed8', 'active'],
    'mps': ['HODL-1', 'Fully compliant and timely vehicle import', '1 Day', 'Monthly', '0', '0', '0', 'active', 'EMP-002'],
    'cps': ['LM-VEH-2', 'On time custom clearance within 3 days of CC memo', '3 Days', 'Daily', 'System', 'HODL-1',
            'active', 'EMP-002'],
    'departments': ['logistics', 'Logistics', 'Y'],
    'lookups': ['frequency', 'Monthly', 'Monthly', '4', 'Y'],
    'ownership': ['LM-VEH-2', 'CP', 'EMP-002', 'add', '2025-07-17', 'Y'],
    'emp_links': ['EMP-002', 'Location', 'BIR', 'add', 'Y'],
}


def template(kind, mdb):
    import io
    import openpyxl
    from openpyxl.styles import Font
    from openpyxl.worksheet.datavalidation import DataValidation
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = 'Data'
    cols = headers(kind)
    ws.append(cols)
    for c in ws[1]:
        c.font = Font(bold=True)
    lists = {}
    for col, field, ck, *_ in SPECS[kind]['cols']:
        if ck.startswith('lookup:'):
            vals = [str(r[0]) for r in mdb.execute('SELECT value FROM main.masters WHERE category=? AND '
                                                   'COALESCE(active,1)=1 ORDER BY sort_order, value', (ck[7:],))]
            if vals and len(','.join(vals)) < 250:
                lists[col] = vals
    for i, col in enumerate(cols, start=1):
        ws.column_dimensions[openpyxl.utils.get_column_letter(i)].width = max(12, len(col) + 4)
        if col in lists:
            letter = openpyxl.utils.get_column_letter(i)
            dv = DataValidation(type='list', formula1='"' + ','.join(lists[col]) + '"', allow_blank=True)
            ws.add_data_validation(dv)
            dv.add(f'{letter}2:{letter}5000')
    ins = wb.create_sheet('Instructions')
    for line in INSTRUCTIONS:
        ins.append([line])
    ins.column_dimensions['A'].width = 120
    ex = wb.create_sheet('Example')
    ex.append(cols)
    ex.append(EXAMPLES.get(kind, []))
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


LEGACY_OUTCOME = {'new': 'added', 'updated': 'updated', 'unchanged': 'skipped', 'skipped': 'skipped',
                  'rejected': 'rejected', 'duplicate': 'rejected'}


def run_legacy(db, mdb, cfg, user, kind, upload_path, file_name, master_path):
    """The old one-request upload routes (employees/import, mps|cps/import_excel) as thin
    wrappers over this engine (C.6): same URL and response shape, owner columns replace
    owners as before, sensitive changes are rejected with a pointer to Master Upload."""
    b, entries = preview(db, mdb, cfg, user, kind, upload_path, file_name, owners_mode='replace', legacy=True,
                         with_entries=True)
    commit(db, mdb, cfg, user, b['id'], master_path=master_path, legacy=True)
    rows = []
    for e in entries:
        o = LEGACY_OUTCOME[e['outcome']]
        reason = e.get('reason', '') or ('unchanged' if e['outcome'] == 'unchanged' else '')
        rows.append({'row': e['row_no'], 'key': e['values'].get(SPECS[kind]['key'][0]) or e['key'], 'outcome': o,
                     'reason': reason})
    n = {k: sum(1 for r in rows if r['outcome'] == k) for k in ('added', 'updated', 'skipped', 'rejected')}
    unchanged = sum(1 for e in entries if e['outcome'] == 'unchanged')
    out = {'batch_id': b['id'], 'added': n['added'], 'updated': n['updated'], 'skipped': n['skipped'],
           'unchanged': unchanged, 'rejected': n['rejected'],
           'errors': [f"Row {r['row']}: {r['reason']}" for r in rows if r['outcome'] == 'rejected'], 'rows': rows}
    out['imported'] = n['added'] + n['updated'] + (unchanged if kind != 'employees' else 0)
    return out
