"""Import a dataset file with the same engine as the UI (plan C.9, DM-3).

  python tools/import_file.py FILE --dataset CODE --dept logistics
         [--mode upsert|insert_only] [--sheet S | --table T]
         [--window-from YYYY-MM-DD --window-to YYYY-MM-DD]
         [--commit-if-clean --yes] [--json] [--data-dir DIR]

Without --commit-if-clean it only previews (writes the batch and its row
outcomes, never dataset records). With --commit-if-clean --yes it commits when
the preview is clean (C.10 E11): zero rejected rows, no duplicate keys, no
structure change, no open decision (reactivation or a row drop).

Unlike migrate.py and restore.py this tool runs while the app is running: the
"committing" marker in the department DB makes app writes wait (C.10 E3).

Exit codes: 0 ok (committed, or a clean preview) · 1 failed · 2 usage ·
3 needs_review (not clean; nothing committed). Every run prints one JSON line
{status, reason_code, batch_id, counts, fix} with --json.
"""
import getpass
import json
import os
import re
import sys

import _cli
from _cli import fail

DEPT_RE = re.compile(r'^[A-Za-z0-9_\-]+$')


def emit(args, status, reason_code, batch, fix, code):
    counts = (batch or {}).get('counts', {})
    data = {'status': status, 'reason_code': reason_code, 'batch_id': (batch or {}).get('id'),
            'counts': counts, 'fix': fix}
    if args.json:
        print(json.dumps(data, default=str))
    else:
        print(f"{status}: batch {data['batch_id']}  " +
              ', '.join(f'{k} {v}' for k, v in counts.items() if isinstance(v, int) and v))
        if reason_code:
            print(f'  reason: {reason_code}' + (f'  fix: {fix}' if fix else ''))
    if status != 'ok':
        print(f'{status}: {reason_code}', file=sys.stderr)
    sys.exit(code)


def main(argv=None):
    p = _cli.parser('Import a dataset file (same engine as the UI)')
    p.add_argument('file')
    g = p.add_mutually_exclusive_group()
    g.add_argument('--sheet')
    g.add_argument('--table')
    p.add_argument('--dataset', required=True)
    p.add_argument('--dept', required=True)
    p.add_argument('--mode', choices=['upsert', 'insert_only'], default='upsert')
    p.add_argument('--window-from')
    p.add_argument('--window-to')
    p.add_argument('--commit-if-clean', action='store_true')
    p.add_argument('--yes', action='store_true')
    args = p.parse_args(argv)
    if args.commit_if_clean:
        _cli.require_yes(args, 'committing writes dataset records')
    if not DEPT_RE.match(args.dept) or args.dept.lower() == 'master':
        _cli.usage('import_file', f"invalid department code '{args.dept}'")
    cfg = _cli.load_config(args)
    path = os.path.join(cfg.DATA_DIR, f'{args.dept}.db')
    if not os.path.isfile(path):
        fail(args, 'dept_not_found', f"No database for department '{args.dept}' at {path}", 'check --dept')

    from database import core
    from services import import_engine as engine
    from services.errors import ApiError
    db = core.connect(path)
    try:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='perf_datasets'").fetchone():
            fail(args, 'migrations_pending', 'This department DB has no dataset tables yet',
                 'run python tools/migrate.py --apply (stop the app first)')
        row = db.execute('SELECT id FROM perf_datasets WHERE code=? AND is_current=1',
                         (args.dataset.upper(),)).fetchone()
        if not row:
            fail(args, 'not_found', f'Dataset {args.dataset} not found in {args.dept}', 'create it in Dataset Setup')
        user = {'username': f'cli:{getpass.getuser()}', 'role': 'master_admin'}
        try:
            b = engine.preview(db, cfg, user, row[0], os.path.abspath(args.file), os.path.basename(args.file),
                               mode=args.mode, sheet=args.sheet, table=args.table,
                               manual_window=(args.window_from, args.window_to))
        except ApiError as e:
            emit(args, 'failed', e.code, None, (e.details or {}).get('fix') or e.detail, 1)
        c = b['counts']
        reasons = []
        if c.get('rejected'):
            reasons.append('rejected_rows')
        if c.get('duplicate'):
            reasons.append('duplicate_key_in_file')
        if b['blocks']:
            reasons.append(b['blocks'][0]['code'])
        if c.get('needs_decision') or c.get('review'):
            reasons.append('decisions_required')
        if reasons:
            emit(args, 'needs_review', reasons[0], b,
                 'open the batch in Data Manager > Import History, or fix the report and run again', 3)
        if not args.commit_if_clean:
            emit(args, 'ok', 'preview_only', b, 'run again with --commit-if-clean --yes to commit', 0)
        try:
            b = engine.commit(db, cfg, user, b['id'], master_path=cfg.MASTER_DB)
        except ApiError as e:
            emit(args, 'failed', e.code, b, e.detail, 1)
        emit(args, 'ok', None, b, None, 0)
    finally:
        db.close()


if __name__ == '__main__':
    main()
