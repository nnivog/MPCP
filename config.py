"""MPCP configuration: the single source of every setting (plan step 0.5 / 0.13).

Every value comes from the environment. See README.md ("Configuration") and
.env.example for the full table. Nothing here prints or logs secret values.
"""
import os
import secrets

APP_ROOT = os.path.dirname(os.path.abspath(__file__))


def _int(name, default):
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return int(default)


def _bool(name, default='0'):
    return str(os.environ.get(name, default)).strip().lower() in ('1', 'true', 'yes', 'on')


def in_container():
    return os.path.exists('/.dockerenv') or bool(os.environ.get('SPACE_ID'))


def _valid_hhmm(v):
    try:
        h, m = str(v).split(':')
        return len(h) == 2 and len(m) == 2 and 0 <= int(h) <= 23 and 0 <= int(m) <= 59
    except (ValueError, AttributeError):
        return False


class ConfigError(Exception):
    """Startup configuration problem; carries a stable code for docs/errors.md."""

    def __init__(self, code, message, fix):
        super().__init__(message)
        self.code, self.message, self.fix = code, message, fix


class Config:
    def __init__(self):
        env_dir = os.environ.get('MPCP_DATA_DIR', '').strip()
        if not env_dir and in_container():
            raise ConfigError('config_missing_data_dir',
                              'MPCP_DATA_DIR is required inside a container',
                              'set MPCP_DATA_DIR=/data (a persistent volume)')
        self.DATA_DIR = os.path.abspath(env_dir or os.path.join(APP_ROOT, 'data'))
        self.MASTER_DB = os.path.join(self.DATA_DIR, 'master.db')
        self.BACKUP_DIR = os.path.join(self.DATA_DIR, 'backups')
        self.REPORTS_DIR = os.path.join(self.DATA_DIR, 'reports')
        self.LOG_DIR = os.path.join(self.DATA_DIR, 'logs')
        self.APP_LOCK = os.path.join(self.DATA_DIR, '.app.lock.db')
        self.MIGRATE_LOCK = os.path.join(self.DATA_DIR, '.migrate.lock.db')
        self.SENTINEL = os.path.join(self.DATA_DIR, '.persist-sentinel')
        self.RESTORE_PENDING = os.path.join(self.DATA_DIR, 'restore-pending')
        # evidence lives beside the databases, never inside one and never in git
        # (MPCP_WORKFLOW_POLICY.md 3.7); database/backup.py archives this tree
        self.EVIDENCE_DIR = os.path.join(self.DATA_DIR, 'evidence')

        self.SECURE_COOKIES = _bool('MPCP_SECURE_COOKIES')
        samesite = os.environ.get('MPCP_COOKIE_SAMESITE', 'Lax').strip().capitalize()
        self.COOKIE_SAMESITE = samesite if samesite in ('Lax', 'Strict', 'None') else 'Lax'
        if self.COOKIE_SAMESITE == 'None':
            self.SECURE_COOKIES = True  # browsers reject SameSite=None without Secure
        self.SESSION_HOURS = _int('MPCP_SESSION_HOURS', 12)
        self.ADMIN_INITIAL_PASSWORD = os.environ.get('MPCP_ADMIN_INITIAL_PASSWORD', '')
        self.ALLOW_NO_ADMIN = _bool('MPCP_ALLOW_NO_ADMIN')
        self.TRUSTED_PROXIES = _int('MPCP_TRUSTED_PROXIES', 0)
        self.LOGIN_MAX_ATTEMPTS = _int('MPCP_LOGIN_MAX_ATTEMPTS', 5)
        self.LOGIN_LOCK_MINUTES = _int('MPCP_LOGIN_LOCK_MINUTES', 15)
        self.LOGIN_IP_MAX_ATTEMPTS = _int('MPCP_LOGIN_IP_MAX_ATTEMPTS', 50)
        self.BUSY_TIMEOUT_MS = _int('MPCP_BUSY_TIMEOUT_MS', 5000)
        self.BACKUP_KEEP = _int('MPCP_BACKUP_KEEP', 30)
        self.RESTORE_MAX_MB = _int('MPCP_RESTORE_MAX_MB', 50)
        self.EVIDENCE_MAX_MB = _int('MPCP_EVIDENCE_MAX_MB', 10)
        # the local time a scheduled daily backup is taken, HH:MM; empty turns it
        # off. A clock time rather than an interval, so it lands in the quiet part
        # of the night whatever time the app was last restarted.
        at = os.environ.get('MPCP_BACKUP_DAILY_AT', '02:00').strip()
        if at and not _valid_hhmm(at):
            # a typo here would otherwise become a silent 02:00, and the first
            # anyone would know is that backups happen at the wrong time
            raise ConfigError('config_bad_backup_time',
                              f"MPCP_BACKUP_DAILY_AT is '{at}', which is not a time",
                              'use HH:MM in 24-hour local time, such as 02:00, or set it empty '
                              'to turn the scheduled backup off')
        self.BACKUP_DAILY_AT = at
        self.AUTO_MIGRATE = _bool('MPCP_AUTO_MIGRATE', '1')
        self.PORT = _int('MPCP_PORT', 7860)
        self.HOST = os.environ.get('MPCP_HOST', '127.0.0.1')
        # one process, several threads: the app lock refuses a second process, the
        # daily backup thread is correct only because of that, and SQLite admits one
        # writer. Threads are the only concurrency this design has (N8, OD-I7).
        self.THREADS = max(1, _int('MPCP_THREADS', 8))

    def ensure_dirs(self):
        for d in (self.DATA_DIR, self.BACKUP_DIR, self.REPORTS_DIR, self.LOG_DIR,
                  self.EVIDENCE_DIR):
            os.makedirs(d, exist_ok=True)

    def secret_key(self):
        """Return (key, source). Source is 'environment' or 'file'; never the value."""
        env = os.environ.get('MPCP_SECRET_KEY') or os.environ.get('SECRET_KEY')
        if env:
            return env, 'environment'
        path = os.path.join(self.DATA_DIR, 'secret.key')
        rotated_marker = os.path.join(self.DATA_DIR, '.secret-rotated')
        # Plan 0.5: the key committed to git is compromised. Rotate it once.
        if os.path.exists(path) and not os.path.exists(rotated_marker):
            os.replace(path, path + '.compromised')
        if not os.path.exists(path):
            with open(path, 'w') as f:
                f.write(secrets.token_hex(32))
            with open(rotated_marker, 'w') as f:
                f.write('rotated\n')
        with open(path) as f:
            return f.read().strip(), 'file'


def load():
    return Config()
