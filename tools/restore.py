"""Restore a backup (the app must be stopped).
python tools/restore.py --list | <backup-id> [--dry-run] [--yes] [--data-dir DIR] [--json]"""
import _cli

p = _cli.parser(__doc__)
p.add_argument('backup_id', nargs='?')
p.add_argument('--list', action='store_true')
p.add_argument('--dry-run', action='store_true')
p.add_argument('--yes', action='store_true', help='confirm the restore (required when not interactive)')
a = p.parse_args()
cfg = _cli.load_config(a)
from database import backup  # noqa: E402

if a.list:
    bl = backup.list_backups(cfg)
    _cli.out(a, bl, '\n'.join(f"{b['id']}  {b['kind']}  {b['created_at']}" for b in bl) or 'no backups')
    raise SystemExit(0)
if not a.backup_id:
    p.error('a backup id (or --list) is required')
if _cli.app_running(cfg):
    _cli.fail(a, 'app_running', 'the MPCP app is running on this data directory', 'stop the app, then re-run')
if not a.dry_run:
    _cli.require_yes(a, f'Restoring {a.backup_id} replaces every database in {cfg.DATA_DIR}')
try:
    plan = backup.restore(cfg, a.backup_id, dry_run=a.dry_run)
except backup.BackupError as e:
    _cli.fail(a, e.code, e.message, 'run restore.py --list to see valid backups', e.details)
_cli.out(a, plan, ('would restore ' if a.dry_run else 'restored ') + ', '.join(plan['files'])
         + (f" and {plan['evidence_files']} evidence file(s), replacing the whole evidence tree"
            if plan.get('evidence_files') is not None else
            '\nthis backup predates evidence: the evidence tree is left as it is')
         + ('' if a.dry_run else f"\npre-restore copy: {plan['pre_restore_backup']}"))
