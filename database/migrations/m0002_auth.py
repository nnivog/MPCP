"""0002: login security columns (plan 0.6 / 1.6).

users.must_change_password, failed_logins, locked_until, lock_count and the
login_attempts table (per client IP, covers unknown usernames too).

Because the session signing key and the password hashes were committed to git,
every master_admin account is flagged to change its password, whether or not
its hash matches the documented factory password.
"""
from database.migrations import add_columns

ID = 2
NAME = 'auth'


def master(conn, ctx):
    add_columns(conn, 'users', [
        ('must_change_password', 'INTEGER DEFAULT 0'),
        ('failed_logins', 'INTEGER DEFAULT 0'),
        ('locked_until', "TEXT DEFAULT ''"),
        ('lock_count', 'INTEGER DEFAULT 0'),
    ])
    conn.execute("""CREATE TABLE IF NOT EXISTS login_attempts(
        id INTEGER PRIMARY KEY AUTOINCREMENT, ip TEXT NOT NULL, username TEXT DEFAULT '',
        ts TEXT NOT NULL, ok INTEGER DEFAULT 0)""")
    conn.execute('CREATE INDEX IF NOT EXISTS idx_login_attempts_ip_ts ON login_attempts(ip, ts)')
    conn.execute("UPDATE users SET must_change_password=1 WHERE role='master_admin'")
