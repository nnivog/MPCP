"""Read-only probe for a performance dataset file (plan DM-0, C.9, T27).

Checks a Power Query export against the C.0 standard format before anything is
imported, and lists every value MPCP would reject, so the report can be fixed first.

  python tools/probe_dataset.py FILE [--sheet S | --table T]
         (--definition docs/datasets/stpl_gdr.json | --code C --key Doc_No+Doc_Line --companies STPL --cps A,B)
         [--dept logistics] [--window-from YYYY-MM-DD --window-to YYYY-MM-DD] [--strict] [--json]

  --dept opens data/<dept>.db READ-ONLY (sqlite mode=ro) to check employees,
  owners on the event date, branches, sectors and FY locks. Without --dept only
  the file-level checks run.

Exit codes: 0 clean (or findings without --strict) · 3 findings with --strict,
or a structure change · 1 operational failure (unreadable file, limits) · 2 usage error.
The probe never writes: not to the database, not to the data directory.
"""
import collections
import json
import os
import re
import sqlite3
import sys

import _cli  # noqa: F401  (puts the repo root on sys.path)
from services import dataset_rules as R
from services.import_readers import ReadError, open_rows, read_report_range

DEPT_RE = re.compile(r'^[A-Za-z0-9_\-]+$')


def usage(msg):
    print(f'probe_dataset: usage error: {msg}', file=sys.stderr)
    sys.exit(2)


def fail(args, code, message, fix=None, details=None):
    if args.json:
        print(json.dumps({'ok': False, 'code': code, 'message': message, 'fix': fix, 'details': details or {}},
                         default=str))
    print(f'error [{code}]: {message}', file=sys.stderr)
    if fix:
        print(f'  fix: {fix}', file=sys.stderr)
    for k, v in (details or {}).items():
        print(f'  {k}: {v}', file=sys.stderr)
    sys.exit(1)


# ── definition ─────────────────────────────────────────────────────────────

def load_definition(args):
    if args.definition:
        try:
            with open(args.definition, encoding='utf-8') as f:
                d = json.load(f)
        except FileNotFoundError:
            usage(f'definition file not found: {args.definition}')
        except json.JSONDecodeError as e:
            usage(f'definition is not valid JSON: {e}')
    else:
        if not (args.key and args.companies and args.cps):
            usage('give --definition FILE, or all of --key, --companies and --cps')
        d = {'code': args.code or 'INLINE', 'key': args.key,
             'companies': [c for c in args.companies.split(',') if c.strip()],
             'cps': [c for c in args.cps.split(',') if c.strip()]}
    key = d.get('key', 'Doc_No+Doc_Line')
    if key not in R.KEYS:
        usage(f"definition key must be one of {sorted(R.KEYS)}, got '{key}'")
    if not d.get('companies'):
        usage('definition needs at least one allowed company')
    owner_check = d.get('owner_check', 'reject')
    if owner_check not in ('reject', 'warn'):
        usage("definition owner_check must be 'reject' or 'warn'")
    return {
        'code': d.get('code', ''), 'key': key, 'with_line': R.KEYS[key],
        'companies': {R.canon_code(c) for c in d['companies']},
        'cps': {R.canon_code(c) for c in d.get('cps', [])},
        'owner_check': owner_check, 'date_format': d.get('date_format') or None,
    }


# ── read-only reference data ───────────────────────────────────────────────

class Refs:
    """Everything the checks need from the department DB, loaded once into memory
    maps (plan C.10 E1). The connection is opened read-only and closed at once."""

    def __init__(self, path):
        uri = 'file:' + path.replace('\\', '/') + '?mode=ro'
        conn = sqlite3.connect(uri, uri=True)
        try:
            q = conn.execute
            self.emps = collections.defaultdict(list)       # EMP_CODE -> [(id, deleted_at)]
            for eid, code, deleted in q('SELECT id, emp_code, deleted_at FROM employees'):
                if code:
                    self.emps[R.canon_code(code)].append((eid, deleted))
            self.cps = {}                                     # CP_REF -> (id, status, deleted_at)
            for cid, ref, status, deleted in q('SELECT id, ref, status, deleted_at FROM cps'):
                k = R.canon_code(ref)
                if k not in self.cps or self.cps[k][2]:      # prefer a live row over a deleted one
                    self.cps[k] = (cid, status or 'active', deleted)
            self.owners = collections.defaultdict(list)     # cp_id -> [(emp_id, from, to)]
            for cp_id, emp_id, vf, vt in q("SELECT cp_id, emp_id, valid_from, valid_to FROM cp_assignments "
                                           "WHERE responsibility='owner'"):
                self.owners[cp_id].append((emp_id, vf or '1900-01-01', vt))
            self.locations = {R.canon_code(c): lid for lid, c in q('SELECT id, code FROM locations')}
            self.sectors = {R.canon_code(c): sid for sid, c in q('SELECT id, code FROM sectors')}
            self.emp_locs = collections.defaultdict(set)
            for e, l in q('SELECT emp_id, loc_id FROM emp_locations'):
                self.emp_locs[e].add(l)
            self.emp_secs = collections.defaultdict(set)
            for e, s in q('SELECT emp_id, sector_id FROM emp_sectors'):
                self.emp_secs[e].add(s)
            self.locked = {fy for fy, locked in q('SELECT fy, locked FROM perf_cache') if locked}
        finally:
            conn.close()

    def owner_rows(self, cp_id, emp_ids, day):
        d = day.isoformat()
        return [e for e, vf, vt in self.owners.get(cp_id, ())
                if e in emp_ids and vf <= d and (vt is None or vt == '' or vt >= d)]


# ── probe ──────────────────────────────────────────────────────────────────

def as_date(v):
    d, _ = R.parse_date(v)
    return d


def probe(args, rows, defn, refs):
    from services import calendar_service as cal
    from services.errors import ApiError

    idx = {h.strip().lower(): i for i, h in enumerate(rows.header) if h and h.strip()}
    required = list(R.REQUIRED) + (['Doc_Line'] if defn['with_line'] else [])
    missing = [c for c in required if c.lower() not in idx]
    out = {'ok': True, 'definition': defn['code'], 'source': rows.source, 'file': rows.info,
           'db_checks': refs is not None, 'rows': 0, 'rows_rejected': 0,
           'structure': {'missing': missing, 'found': rows.header},
           'duplicates': [], 'event_date': {'min': None, 'max': None}, 'window': None,
           'rejects': {}, 'warnings': {}, 'owner_gaps': [], 'file_findings': [], 'definition_findings': []}
    if missing:
        out['file_findings'].append({'code': 'structure_changed', 'missing': missing,
                                     'fix': 'add the missing C.0 columns in Power Query (docs/powerquery/)'})
        for _ in rows.rows:
            out['rows'] += 1
        return out

    def col(values, name):
        i = idx.get(name.lower())
        return values[i] if i is not None and i < len(values) else None

    if refs is not None:
        out['definition_findings'] = [{'code': 'definition_cp_unknown', 'cp': c,
                                       'fix': 'create this CP in MPCP, or correct the definition'}
                                      for c in sorted(defn['cps']) if c not in refs.cps or refs.cps[c][2]]

    rejects = collections.defaultdict(collections.Counter)
    warnings = collections.Counter()
    keys = collections.defaultdict(list)
    gaps = {}
    windows = set()
    days = collections.Counter()
    dmin = dmax = None
    for row_no, values in rows.rows:
        out['rows'] += 1
        reasons = []

        def reject(code, value):
            reasons.append(code)
            rejects[code][R.canon(value) or '(blank)'] += 1

        company, cp_ref = R.canon_code(col(values, 'Company')), R.canon_code(col(values, 'CP_Ref'))
        doc_no, doc_line = R.canon(col(values, 'Doc_No')), R.canon(col(values, 'Doc_Line'))
        if not doc_no or (defn['with_line'] and not doc_line):
            reject('missing_key', f'{doc_no}|{doc_line}')
        else:
            keys[R.record_key(company, doc_no, doc_line if defn['with_line'] else '', cp_ref)].append(row_no)
        if company not in defn['companies']:
            reject('company_not_allowed', company)
        if cp_ref not in defn['cps']:
            reject('cp_not_linked', cp_ref)
        if R.norm_status(col(values, 'Status')) is None:
            reject('invalid_status', col(values, 'Status'))
        wf, wt = col(values, 'Window_From'), col(values, 'Window_To')
        if wf is not None or wt is not None:
            windows.add((R.canon(wf), R.canon(wt)))

        day, date_err = R.parse_date(col(values, 'Event_Date'), defn['date_format'])
        conv = None
        if date_err:
            reject(date_err, col(values, 'Event_Date'))
        else:
            days[day] += 1
            dmin = day if dmin is None or day < dmin else dmin
            dmax = day if dmax is None or day > dmax else dmax
            try:
                conv = cal.ad_to_bs(day)
            except ApiError:
                reject('date_out_of_range', day.isoformat())
            if conv and refs is not None and conv['fy'] in refs.locked:
                reject('fy_locked', conv['fy'])
            fy_col = R.canon(col(values, 'FY'))
            if conv and fy_col and fy_col != conv['fy']:
                warnings['fy_mismatch'] += 1

        if refs is not None:
            emp_code = R.canon_code(col(values, 'Emp_Code'))
            branch, sector = R.canon_code(col(values, 'Branch_Code')), R.canon_code(col(values, 'Sector_Code'))
            if branch not in refs.locations:
                reject('unknown_branch', branch)
            if sector not in refs.sectors:
                reject('unknown_sector', sector)
            cp = refs.cps.get(cp_ref)
            if cp_ref in defn['cps'] and (cp is None or cp[2]):
                reject('unknown_cp', cp_ref)
            elif cp and cp[1] != 'active':
                warnings['cp_closed_today'] += 1
            emp_rows = refs.emps.get(emp_code, [])
            if not emp_rows:
                reject('unknown_emp', emp_code)
            elif cp and not cp[2] and day:
                owners = refs.owner_rows(cp[0], {e for e, _ in emp_rows}, day)
                if len(set(owners)) > 1:
                    reject('ambiguous_emp', emp_code)
                elif not owners:
                    if defn['owner_check'] == 'reject':
                        reject('not_owner_on_date', f'{emp_code} on {cp_ref}')
                    else:
                        warnings['not_owner_on_date'] += 1
                    g = gaps.setdefault((emp_code, cp_ref), {'emp': emp_code, 'cp': cp_ref,
                                                             'earliest': day.isoformat(), 'rows': 0})
                    g['rows'] += 1
                    g['earliest'] = min(g['earliest'], day.isoformat())
                else:
                    emp_id = owners[0]
                    deleted = dict(emp_rows).get(emp_id)
                    if deleted:
                        warnings['emp_inactive_today'] += 1
                    loc_id, sec_id = refs.locations.get(branch), refs.sectors.get(sector)
                    if loc_id and loc_id not in refs.emp_locs.get(emp_id, ()):
                        warnings['emp_not_linked_branch'] += 1
                    if sec_id and sec_id not in refs.emp_secs.get(emp_id, ()):
                        warnings['emp_not_linked_sector'] += 1
        if reasons:
            out['rows_rejected'] += 1

    dups = [{'key': k, 'rows': v} for k, v in keys.items() if len(v) > 1]
    for d in dups:
        rejects['duplicate_key'][d['key']] += len(d['rows'])
    out['duplicates'] = dups

    # coverage window (C.5): columns, else manual flags, else the ReportRange table
    if len(windows) > 1:
        out['file_findings'].append({'code': 'window_inconsistent', 'values': sorted(windows)[:10],
                                     'fix': 'Window_From/Window_To must be the same on every row'})
    win = None
    if len(windows) == 1:
        win = next(iter(windows))
    elif args.window_from and args.window_to:
        win = (args.window_from, args.window_to)
    else:
        rr = read_report_range(args.file)
        if rr:
            win = (R.canon(rr[0]), R.canon(rr[1]))
    if win:
        w0, w1 = as_date(win[0]), as_date(win[1])
        out['window'] = {'from': w0.isoformat() if w0 else win[0], 'to': w1.isoformat() if w1 else win[1]}
        if w0 and w1 and dmin and dmax:
            outside = sum(n for d, n in days.items() if d < w0 or d > w1)
            if outside:
                warnings['outside_window'] += outside
            span, wspan = (dmax - dmin).days + 1, (w1 - w0).days + 1
            if wspan > 0 and span * 2 < wspan:
                out['file_findings'].append({'code': 'short_span', 'severity': 'warning',
                                             'detail': f'Event_Date covers {span} of {wspan} window days',
                                             'fix': 'check the export is complete before importing'})
    out['event_date'] = {'min': dmin.isoformat() if dmin else None, 'max': dmax.isoformat() if dmax else None}
    out['rejects'] = {k: dict(v.most_common()) for k, v in sorted(rejects.items())}
    out['warnings'] = dict(warnings)
    out['owner_gaps'] = sorted(gaps.values(), key=lambda g: (g['emp'], g['cp']))
    return out


def has_findings(out):
    blocking = [f for f in out['file_findings'] if f.get('severity') != 'warning']
    return bool(out['rejects'] or out['duplicates'] or blocking or out['definition_findings'])


def render(out):
    lines = [f"Probe: {out['source']} - definition {out['definition'] or '(inline)'}",
             f"Rows: {out['rows']}  rejected: {out['rows_rejected']}  "
             f"Event_Date: {out['event_date']['min']} .. {out['event_date']['max']}"]
    if out['window']:
        lines.append(f"Coverage window: {out['window']['from']} .. {out['window']['to']}")
    if not out['db_checks']:
        lines.append('Database checks skipped (no --dept): employees, owners, branches, sectors and FY locks not checked')
    if out['structure']['missing']:
        lines.append(f"STRUCTURE CHANGED: missing columns {', '.join(out['structure']['missing'])}")
        lines.append(f"  found: {', '.join(h for h in out['structure']['found'] if h)}")
    for f in out['file_findings']:
        if f['code'] != 'structure_changed':
            lines.append(f"{f['code']}: {f.get('detail') or f.get('values')}  fix: {f['fix']}")
    for f in out['definition_findings']:
        lines.append(f"definition: CP {f['cp']} does not exist in MPCP  fix: {f['fix']}")
    if out['duplicates']:
        lines.append(f"Duplicate keys: {len(out['duplicates'])}")
        for d in out['duplicates'][:20]:
            lines.append(f"  {d['key']} rows {d['rows']}")
    for code, vals in out['rejects'].items():
        if code == 'duplicate_key':
            continue
        total = sum(vals.values())
        shown = ', '.join(f'{v} x{n}' for v, n in list(vals.items())[:8])
        lines.append(f"Rejected {code}: {total} rows - {shown}")
        lines.append(f"  fix: {R.FIXES.get(code, '')}")
    for g in out['owner_gaps'][:20]:
        lines.append(f"Owner gap: {g['emp']} on {g['cp']} x {g['rows']}, earliest {g['earliest']}")
    for code, n in out['warnings'].items():
        lines.append(f"Warning {code}: {n}  ({R.WARNINGS.get(code, '')})")
    lines.append('Result: ' + ('findings, fix them in the report before importing' if has_findings(out)
                               else 'clean'))
    return '\n'.join(lines)


def main(argv=None):
    p = _cli.parser('Read-only probe of a dataset file against the C.0 standard format')
    p.add_argument('file')
    g = p.add_mutually_exclusive_group()
    g.add_argument('--sheet')
    g.add_argument('--table')
    p.add_argument('--definition')
    p.add_argument('--code')
    p.add_argument('--key', choices=sorted(R.KEYS))
    p.add_argument('--companies')
    p.add_argument('--cps')
    p.add_argument('--dept')
    p.add_argument('--window-from')
    p.add_argument('--window-to')
    p.add_argument('--strict', action='store_true', help='exit 3 when anything would be rejected')
    args = p.parse_args(argv)
    try:  # a report value outside the console code page must never crash the probe
        sys.stdout.reconfigure(errors='replace')
    except (AttributeError, ValueError):
        pass
    defn = load_definition(args)

    refs = None
    if args.dept:
        if not DEPT_RE.match(args.dept) or args.dept.lower() == 'master':
            usage(f"invalid department code '{args.dept}'")
        if args.data_dir:
            os.environ['MPCP_DATA_DIR'] = os.path.abspath(args.data_dir)
        import config
        try:
            cfg = config.load()  # no ensure_dirs(): the probe creates nothing
        except config.ConfigError as e:
            fail(args, e.code, e.message, e.fix)
        path = os.path.join(cfg.DATA_DIR, f'{args.dept}.db')
        if not os.path.isfile(path):
            fail(args, 'dept_not_found', f"No database for department '{args.dept}' at {path}",
                 'check --dept and --data-dir')
        try:
            refs = Refs(path)
        except sqlite3.Error as e:
            fail(args, 'db_unreadable', f'Cannot read {path}: {e}', 'check the file is an MPCP department DB')

    try:
        rows = open_rows(args.file, sheet=args.sheet, table=args.table)
        out = probe(args, rows, defn, refs)
    except ReadError as e:
        fail(args, e.code, e.message, e.fix, e.details)

    findings = has_findings(out)
    out['ok'] = not findings
    if args.json:
        print(json.dumps(out, default=str))
    else:
        print(render(out))
    if out['structure']['missing']:
        sys.exit(3)
    sys.exit(3 if (args.strict and findings) else 0)


if __name__ == '__main__':
    main()
