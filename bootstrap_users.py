"""The accounts the desktop build ships with, created once on first run.

**No credential lives in this repository.** Ground rule 8 says no password is
printed in output, logs or documents, and a password committed to source is the
worst version of that — it outlives the machine, the branch and the person. The
accounts are read instead from `desktop_users.json`, which is gitignored and
bundled into the exe at build time. `desktop_users.example.json` shows the shape.

The passwords in that file are **initial** ones. Each account is created with
`must_change_password=1`, the flag `ensure_admin()` already sets for an account
made from MPCP_ADMIN_INITIAL_PASSWORD, and the app's own guard then refuses every
route but the password change until a real one is set. That is what lets a build
ship with a memorable first password without relaxing the policy in
`tools/create_admin.py` — the policy that closed the factory-password hole in
Phase 0 — and without that password surviving first use.

Nothing here runs twice: an account that already exists is left alone, so a
password the owner has since changed is never reset by a restart.
"""
import datetime
import json
import os
import random
import string
import sys

from database import core
from database.demo import hash_password

FILENAME = 'desktop_users.json'


def _app_root():
    """Where the bundle unpacked itself, or the project folder when not frozen."""
    return getattr(sys, '_MEIPASS', os.path.dirname(os.path.abspath(__file__)))


def load_users(path=None):
    """[{username, password, full_name, role}] from desktop_users.json.

    Returns [] when the file is absent, which is the right answer for a checkout
    that has never been configured: no accounts, and `ensure_admin()` then
    reports there is no master_admin rather than inventing one.
    """
    path = path or os.path.join(_app_root(), FILENAME)
    if not os.path.exists(path):
        return []
    with open(path, encoding='utf-8') as f:
        data = json.load(f)
    users = data.get('users', data if isinstance(data, list) else [])
    for u in users:
        missing = {'username', 'password'} - set(u)
        if missing:
            raise ValueError(f'{FILENAME}: an entry is missing {sorted(missing)}')
    return users


def _uid():
    return ''.join(random.choices(string.ascii_lowercase + string.digits, k=8))


def ensure_desktop_users(cfg, path=None):
    """Create any configured account that does not exist. Returns the names created."""
    users = load_users(path)
    if not users:
        print(f'no {FILENAME} beside the application: no accounts created')
        return []
    m = core.connect(cfg.MASTER_DB)
    created = []
    try:
        for u in users:
            name = u['username'].strip().lower()
            if m.execute('SELECT 1 FROM users WHERE username=?', (name,)).fetchone():
                continue
            m.execute(
                'INSERT INTO users(id,username,password_hash,full_name,role,dept_code,emp_code,'
                'active,created_at,must_change_password) VALUES(?,?,?,?,?,?,?,?,?,?)',
                (_uid(), name, hash_password(u['password']), u.get('full_name') or name.title(),
                 u.get('role') or 'master_admin', u.get('dept_code'), u.get('emp_code') or '',
                 1, datetime.datetime.now().isoformat(), 1))
            created.append(name)
        if created:
            m.commit()
            # names only: the passwords are never printed (ground rule 8)
            print(f'created account(s): {", ".join(created)} '
                  f'(each must set a password at first sign-in)')
    finally:
        m.close()
    return created
