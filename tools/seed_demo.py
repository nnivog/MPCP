"""Seed the two synthetic demo departments. Refuses a data directory that already holds data.
python tools/seed_demo.py [--data-dir DIR] [--json]"""
import os
import sqlite3

import _cli

p = _cli.parser(__doc__)
a = p.parse_args()
cfg = _cli.load_config(a)
from database import backup, demo, runner  # noqa: E402

for f in backup.db_files(cfg.DATA_DIR):
    c = sqlite3.connect(f)
    try:
        tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        n = (c.execute('SELECT COUNT(*) FROM users').fetchone()[0] if 'users' in tables else 0) + \
            (c.execute('SELECT COUNT(*) FROM employees').fetchone()[0] if 'employees' in tables else 0)
    finally:
        c.close()
    if n:
        _cli.fail(a, 'data_dir_not_empty', f'{cfg.DATA_DIR} already holds data ({os.path.basename(f)})',
                  'use an empty directory, for example --data-dir ./demo-data')
demo.seed(cfg, runner.migrate_all)
users = [(u[1], u[2], u[4], u[5]) for u in demo.USERS]
_cli.out(a, {'ok': True, 'data_dir': cfg.DATA_DIR, 'users': users},
         f'demo data in {cfg.DATA_DIR}\n' + '\n'.join(f'  {u:10} {pw:18} {r:13} {d or "-"}' for u, pw, r, d in users))
