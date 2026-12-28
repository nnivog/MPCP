"""Create a master_admin (non-interactive; reads the password from stdin).
echo 'a-long-password' | python tools/create_admin.py --username admin --password-stdin [--full-name NAME]
The account must change its password at first sign-in."""
import datetime
import random
import string
import sys

import _cli

p = _cli.parser(__doc__)
p.add_argument('--username', required=True)
p.add_argument('--full-name', default='Master Admin')
p.add_argument('--password-stdin', action='store_true', required=True)
a = p.parse_args()
cfg = _cli.load_config(a)
pw = sys.stdin.readline().rstrip('\r\n')
user = a.username.strip().lower()
if len(pw) < 10 or pw.lower() == user or pw == 'admin123':
    _cli.fail(a, 'bad_password', 'the password must be at least 10 characters, not the username, '
              'and not the old factory password')
from database import core, runner  # noqa: E402
from database.demo import hash_password  # noqa: E402

try:
    runner.migrate_all(cfg)
except runner.MigrationError as e:
    _cli.fail(a, e.code, e.message, None, e.details)
m = core.connect(cfg.MASTER_DB)
if m.execute('SELECT 1 FROM users WHERE username=?', (user,)).fetchone():
    _cli.fail(a, 'duplicate_ref', f'user {user} already exists', 'choose another --username')
uid = ''.join(random.choices(string.ascii_lowercase + string.digits, k=8))
m.execute('INSERT INTO users(id,username,password_hash,full_name,role,dept_code,emp_code,active,created_at,'
          'must_change_password) VALUES(?,?,?,?,?,?,?,?,?,?)',
          (uid, user, hash_password(pw), a.full_name, 'master_admin', None, '', 1,
           datetime.datetime.now().isoformat(), 1))
m.commit()
_cli.out(a, {'ok': True, 'id': uid, 'username': user},
         f'master_admin {user} created (must change the password at first sign-in)')
