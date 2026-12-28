"""Clear a user's login lock from the server shell.
python tools/unlock_user.py USERNAME [--data-dir DIR] [--json]"""
import _cli

p = _cli.parser(__doc__)
p.add_argument('username')
a = p.parse_args()
cfg = _cli.load_config(a)
from database import core  # noqa: E402

name = a.username.strip().lower()
m = core.connect(cfg.MASTER_DB)
row = m.execute('SELECT id FROM users WHERE username=?', (name,)).fetchone()
if not row:
    _cli.fail(a, 'not_found', f'user {name} not found')
m.execute("UPDATE users SET locked_until='', failed_logins=0 WHERE id=?", (row['id'],))
m.execute('DELETE FROM login_attempts WHERE username=?', (name,))
m.execute("INSERT INTO audit_log(ts,actor_id,actor_name,action,target_type,target_id,detail,ip) "
          "VALUES(datetime('now'),'','cli','USER_UNLOCK','user',?,?,'')",
          (row['id'], f'Cleared login lock for {name} from the server shell'))
m.commit()
_cli.out(a, {'ok': True, 'username': name}, f'lock cleared for {name}')
