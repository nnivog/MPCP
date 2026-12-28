"""Database migrations.
python tools/migrate.py --status | --dry-run [COPY_DIR] | --apply  [--data-dir DIR] [--json]
--dry-run runs every pending migration on copies and reports changes and duplicate checks;
the originals are never written."""
import os
import tempfile

import _cli

p = _cli.parser(__doc__)
grp = p.add_mutually_exclusive_group(required=True)
grp.add_argument('--status', action='store_true')
grp.add_argument('--dry-run', nargs='?', const='', metavar='COPY_DIR')
grp.add_argument('--apply', action='store_true')
a = p.parse_args()
cfg = _cli.load_config(a)
from database import runner  # noqa: E402

if a.status:
    st = {os.path.basename(x): {'version': runner.version_of(x), 'pending': [m.ID for m in runner.pending_for(x)]}
          for x in runner.all_db_paths(cfg.DATA_DIR) if os.path.exists(x)}
    _cli.out(a, st, '\n'.join(f"{k}: version {v['version']}, pending {v['pending'] or 'none'}" for k, v in st.items()))
elif a.dry_run is not None:
    d = a.dry_run or tempfile.mkdtemp(prefix='mpcp-dryrun-')
    rep = runner.dry_run(cfg, d)
    lines = []
    for r in rep:
        lines.append(f"{r['db']}: {r['status']} pending={r['pending']}")
        lines += [f'   {c}' for c in r['changes']]
        if r.get('error'):
            lines.append(f"   ERROR {r['error']}")
        lines += [f'   schema diff: {x}' for x in r.get('schema_diff') or []]
    lines.append(f'copies and reports in {d}; originals untouched')
    _cli.out(a, {'copy_dir': d, 'databases': rep}, '\n'.join(lines))
    if any(r['status'] != 'ok' for r in rep):
        raise SystemExit(1)
else:
    if _cli.app_running(cfg):
        _cli.fail(a, 'app_running', 'the MPCP app is running on this data directory', 'stop the app, then re-run')
    try:
        res = runner.migrate_all(cfg)
    except runner.MigrationError as e:
        _cli.fail(a, e.code, e.message, 'see the log, fix the cause, or restore the pre-migration backup', e.details)
    _cli.out(a, res, 'nothing pending' if not res['applied'] else
             '\n'.join(f'{os.path.basename(k)}: applied {v}' for k, v in res['applied'].items()) + f"\nbackup: {res['backup']}")
