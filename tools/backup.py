"""Create or list backups.  python tools/backup.py [--list] [--note TEXT] [--data-dir DIR] [--json]"""
import _cli

p = _cli.parser(__doc__)
p.add_argument('--list', action='store_true', help='list kept backups')
p.add_argument('--note', default='', help='note stored in the manifest')
a = p.parse_args()
cfg = _cli.load_config(a)
from database import backup  # noqa: E402

if a.list:
    bl = backup.list_backups(cfg)
    _cli.out(a, bl, '\n'.join(f"{b['id']}  {b['kind']}{' (pinned)' if b.get('pinned') else ''}  {len(b['files'])} files"
                              for b in bl) or 'no backups')
else:
    try:
        m = backup.create_backup(cfg, 'manual', a.note)
    except backup.BackupError as e:
        _cli.fail(a, e.code, e.message, 'free disk space or check permissions on the data directory', e.details)
    _cli.out(a, m, f"backup {m['id']} created ({len(m['files'])} files) in {cfg.BACKUP_DIR}")
