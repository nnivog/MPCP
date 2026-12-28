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
import json
import os
import re
import sqlite3
import sys

import _cli  # also puts the repo root on sys.path
from _cli import fail
from services import dataset_rules as R
from services import dataset_service as DS
from services.import_readers import ReadError, open_rows, read_report_range

DEPT_RE = re.compile(r'^[A-Za-z0-9_\-]+$')


def usage(msg):
    _cli.usage('probe_dataset', msg)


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
    return DS.definition_from_file(d)


# ── read-only reference data ───────────────────────────────────────────────

def load_refs(path):
    """The import engine's reference maps (dataset_service.Refs), read through a
    read-only connection (mode=ro) that is closed at once."""
    uri = 'file:' + path.replace('\\', '/') + '?mode=ro'
    conn = sqlite3.connect(uri, uri=True)
    try:
        return DS.Refs(conn)
    finally:
        conn.close()


# ── probe ──────────────────────────────────────────────────────────────────

def probe(args, rows, defn, refs):
    """The same row checks the import engine runs (dataset_service.Checker)."""
    chk = DS.Checker(rows.header, defn, refs)
    out = {'ok': True, 'definition': defn['code'], 'source': rows.source, 'file': rows.info,
           'db_checks': refs is not None, 'rows': 0, 'rows_rejected': 0,
           'structure': {'missing': chk.missing, 'found': rows.header},
           'duplicates': [], 'event_date': {'min': None, 'max': None}, 'window': None,
           'rejects': {}, 'warnings': {}, 'owner_gaps': [], 'file_findings': [], 'definition_findings': []}
    if chk.missing:
        out['file_findings'].append({'code': 'structure_changed', 'missing': chk.missing,
                                     'fix': 'add the missing C.0 columns in Power Query (docs/powerquery/)'})
        for _ in rows.rows:
            out['rows'] += 1
        return out
    if refs is not None:
        out['definition_findings'] = [{'code': 'definition_cp_unknown', 'cp': c,
                                       'fix': 'create this CP in MPCP, or correct the definition'}
                                      for c in sorted(defn['cps']) if c not in refs.cps or refs.cps[c][2]]
    for row_no, values in rows.rows:
        chk.row(row_no, values)
    rr = None
    if not chk.windows and not (args.window_from and args.window_to):
        rr = read_report_range(args.file)
    window = chk.window((args.window_from, args.window_to), rr)
    out.update(chk.summary(window))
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
            refs = load_refs(path)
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
        sys.exit(_cli.NEEDS_REVIEW)
    sys.exit(_cli.NEEDS_REVIEW if (args.strict and findings) else 0)


if __name__ == '__main__':
    main()
