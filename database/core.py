"""SQLite connection helpers, exclusive lock files and explicit transactions.

Threading model (plan 0.5c): every request opens its own connections; no
connection object is shared or cached across threads. The app-lifetime lock
connection is opened once at startup and never used by request handlers.
"""
import contextlib
import sqlite3
import time

BUSY_TIMEOUT_MS = 5000


class Busy(Exception):
    """A write could not get the database lock within the busy timeout."""


class LockHeld(Exception):
    """Another process holds an exclusive lock file."""


def connect(path, autocommit=False, busy_ms=None):
    """Open a connection. autocommit=True gives isolation_level=None so the caller
    controls transactions explicitly with BEGIN IMMEDIATE / COMMIT."""
    ms = BUSY_TIMEOUT_MS if busy_ms is None else busy_ms
    conn = sqlite3.connect(path, timeout=ms / 1000.0,
                           isolation_level=None if autocommit else '',
                           check_same_thread=True)
    conn.row_factory = sqlite3.Row
    conn.execute(f'PRAGMA busy_timeout = {int(ms)}')
    return conn


def is_busy_error(exc):
    msg = str(exc).lower()
    return isinstance(exc, sqlite3.OperationalError) and ('locked' in msg or 'busy' in msg)


@contextlib.contextmanager
def immediate(conn):
    """Run a block in one BEGIN IMMEDIATE transaction on an existing connection.
    Any pending implicit transaction is committed first so BEGIN is valid."""
    if conn.in_transaction:
        conn.commit()
    try:
        conn.execute('BEGIN IMMEDIATE')
    except sqlite3.OperationalError as e:
        if is_busy_error(e):
            raise Busy(str(e))
        raise
    try:
        yield conn
    except BaseException:
        if conn.in_transaction:
            conn.execute('ROLLBACK')
        raise
    else:
        conn.execute('COMMIT')


def attach(conn, path, alias):
    """ATTACH must run outside a transaction."""
    names = [r[1] for r in conn.execute('PRAGMA database_list')]
    if alias in names:
        return
    if conn.in_transaction:
        conn.commit()
    conn.execute(f"ATTACH DATABASE ? AS {alias}", (path,))


class FileLock:
    """Exclusive lock held through an SQLite EXCLUSIVE transaction on a small
    lock database. Works the same on Windows and Linux, needs only the stdlib,
    and is released automatically when the holding process dies."""

    def __init__(self, path):
        self.path = path
        self.conn = None

    def acquire(self, timeout_s=0.0):
        deadline = time.monotonic() + timeout_s
        while True:
            conn = sqlite3.connect(self.path, timeout=0, isolation_level=None)
            try:
                conn.execute('PRAGMA busy_timeout = 0')
                conn.execute('BEGIN EXCLUSIVE')
                conn.execute('CREATE TABLE IF NOT EXISTS lock(id INTEGER)')
                self.conn = conn
                return self
            except sqlite3.OperationalError as e:
                conn.close()
                if not is_busy_error(e):
                    raise
                if time.monotonic() >= deadline:
                    raise LockHeld(self.path)
                time.sleep(0.2)

    def release(self):
        if self.conn is not None:
            try:
                self.conn.execute('ROLLBACK')
            except sqlite3.Error:
                pass
            self.conn.close()
            self.conn = None

    def held_elsewhere(self):
        """True when another process holds the lock (probe without waiting)."""
        try:
            self.acquire(0)
        except LockHeld:
            return True
        self.release()
        return False

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.release()


def table_columns(conn, table, schema='main'):
    return [r[1] for r in conn.execute(f'PRAGMA {schema}.table_info("{table}")')]


def tables(conn, schema='main'):
    return [r[0] for r in conn.execute(
        f"SELECT name FROM {schema}.sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
