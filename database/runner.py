"""Migration runner (plan 0.5b / 0.5c / 1.1).

* schema_migrations is tracked separately in every DB file.
* Each migration runs as one explicit BEGIN IMMEDIATE ... COMMIT per DB, on a
  connection with isolation_level=None; executescript() is never used.
* A backup is taken first, only when at least one migration is pending.
* DATA_DIR/.migrate.lock.db (SQLite exclusive lock) stops two processes
  migrating at once; acquisition waits at most 30 s.
* No down-migrations: rollback means restoring the pre-migration backup.
"""
import csv
import datetime
import os
import shutil
import sqlite3
import tempfile

from database import backup as backup_mod
from database import core
from database.migrations import load_all

LOCK_WAIT_S = 30


class MigrationError(Exception):
    def __init__(self, code, message, details=None):
        super().__init__(message)
        self.code, self.message, self.details = code, message, details or {}


def target_of(path):
    return 'master' if os.path.basename(path) == 'master.db' else 'department'


def ensure_table(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS schema_migrations(
        id INTEGER PRIMARY KEY, name TEXT NOT NULL, applied_at TEXT NOT NULL)""")


def applied_ids(conn):
    ensure_table(conn)
    return {r[0] for r in conn.execute('SELECT id FROM schema_migrations')}


def pending_for(path, mods=None):
    mods = mods or load_all()
    tgt = target_of(path)
    conn = core.connect(path, autocommit=True)
    try:
        done = applied_ids(conn)
    finally:
        conn.close()
    return [m for m in mods if hasattr(m, tgt) and m.ID not in done]


def version_of(path):
    conn = core.connect(path, autocommit=True)
    try:
        ids = applied_ids(conn)
        return max(ids) if ids else 0
    finally:
        conn.close()


def all_db_paths(data_dir):
    master = os.path.join(data_dir, 'master.db')
    paths = [master] + [p for p in backup_mod.db_files(data_dir) if os.path.basename(p) != 'master.db']
    return paths


def _write_report(reports_dir, name, rows):
    os.makedirs(reports_dir, exist_ok=True)
    path = os.path.join(reports_dir, name)
    keys = sorted({k for r in rows for k in r})
    with open(path, 'w', newline='', encoding='utf-8') as f:
        w = csv.DictWriter(f, fieldnames=keys)
        w.writeheader()
        w.writerows(rows)
    return path


def migrate_db(path, mods=None, reports_dir=None, ctx=None):
    """Apply pending migrations to one DB. Returns the list of applied ids."""
    mods = mods or load_all()
    tgt = target_of(path)
    ctx = dict(ctx or {})
    ctx.setdefault('db_path', path)
    conn = core.connect(path, autocommit=True)
    applied = []
    try:
        mode = conn.execute('PRAGMA journal_mode').fetchone()[0].lower()
        if mode == 'wal':
            raise MigrationError('migration_failed', f'{path} is in WAL mode; the rollback journal is required',
                                 {'db': path})
        done = applied_ids(conn)
        for m in mods:
            fn = getattr(m, tgt, None)
            if fn is None or m.ID in done:
                continue
            pre = getattr(m, f'precheck_{tgt}', None)
            if pre:
                problems = pre(conn)
                if problems:
                    rep = _write_report(reports_dir or os.path.dirname(path),
                                        f'duplicates-{os.path.splitext(os.path.basename(path))[0]}.csv', problems)
                    raise MigrationError('duplicates_found', f'{len(problems)} duplicate rows block migration {m.ID}',
                                         {'db': path, 'migration': m.ID, 'report': rep, 'count': len(problems)})
            conn.execute('BEGIN IMMEDIATE')
            try:
                fn(conn, ctx)
                conn.execute('INSERT INTO schema_migrations(id,name,applied_at) VALUES(?,?,?)',
                             (m.ID, m.NAME, datetime.datetime.now().isoformat(timespec='seconds')))
                conn.execute('COMMIT')
            except MigrationError:
                if conn.in_transaction:
                    conn.execute('ROLLBACK')
                raise
            except Exception as e:
                if conn.in_transaction:
                    conn.execute('ROLLBACK')
                raise MigrationError('migration_failed', f'migration {m.ID} ({m.NAME}) failed on {path}: {e}',
                                     {'db': path, 'migration': m.ID, 'sql_error': str(e)})
            applied.append(m.ID)
    finally:
        conn.close()
    return applied


def migrate_all(cfg, mods=None, take_backup=True, lock_wait=LOCK_WAIT_S):
    """Startup / migrate.py --apply entry point."""
    mods = mods or load_all()
    cfg.ensure_dirs()
    lock = core.FileLock(cfg.MIGRATE_LOCK)
    try:
        lock.acquire(lock_wait)
    except core.LockHeld:
        raise MigrationError('migrate_lock_held', 'another process holds the migration lock',
                             {'lock': cfg.MIGRATE_LOCK, 'fix': 'stop the other process'})
    try:
        paths = all_db_paths(cfg.DATA_DIR)
        pending = {p: [m.ID for m in pending_for(p, mods)] for p in paths}
        if not any(pending.values()):
            return {'applied': {}, 'backup': None}
        backup_id = None
        if take_backup and any(os.path.getsize(p) > 0 for p in paths if os.path.exists(p)):
            try:
                backup_id = backup_mod.create_backup(cfg, 'pre-migration')['id']
            except backup_mod.BackupError as e:
                raise MigrationError('backup_failed', e.message, e.details)
        result = {}
        for p in paths:
            if not pending[p]:
                continue
            try:
                result[p] = migrate_db(p, mods, cfg.REPORTS_DIR, ctx={'data_dir': cfg.DATA_DIR})
            except MigrationError as e:
                e.details.update({'already_migrated': sorted(k for k in result), 'backup_id': backup_id})
                _log_failure(cfg, e)
                raise
        return {'applied': result, 'backup': backup_id}
    finally:
        lock.release()


def migrate_new_department(cfg, path, mods=None):
    """A brand-new department DB: create it and apply every department migration."""
    return migrate_db(path, mods, cfg.REPORTS_DIR, ctx={'data_dir': cfg.DATA_DIR})


def _log_failure(cfg, e):
    os.makedirs(cfg.LOG_DIR, exist_ok=True)
    ts = datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
    path = os.path.join(cfg.LOG_DIR, f'migrate-{ts}.log')
    with open(path, 'w', encoding='utf-8') as f:
        f.write(f'{e.code}: {e.message}\n')
        for k, v in e.details.items():
            f.write(f'{k}: {v}\n')
    e.details['log'] = path


# ── Schema identity (compared by name, ignoring column order) ──────────────

_CANON = {}


def canonical_schema(target, mods=None):
    if target in _CANON and mods is None:
        return _CANON[target]
    d = tempfile.mkdtemp()
    try:
        path = os.path.join(d, 'master.db' if target == 'master' else 'canon.db')
        migrate_db(path, mods)
        conn = sqlite3.connect(path)
        schema = {t: set(core.table_columns(conn, t)) for t in core.tables(conn)}
        conn.close()
    finally:
        shutil.rmtree(d, ignore_errors=True)
    if mods is None:
        _CANON[target] = schema
    return schema


def schema_diff(path, mods=None):
    canon = canonical_schema(target_of(path), mods)
    conn = sqlite3.connect(path)
    try:
        have = {t: set(core.table_columns(conn, t)) for t in core.tables(conn)}
    finally:
        conn.close()
    diff = []
    for t in sorted(set(canon) | set(have)):
        if t not in have:
            diff.append(f'missing table {t}')
        elif t not in canon:
            continue  # extra legacy tables are tolerated, never dropped
        else:
            for c in sorted(canon[t] - have[t]):
                diff.append(f'missing column {t}.{c}')
            for c in sorted(have[t] - canon[t]):
                diff.append(f'extra column {t}.{c}')
    return diff


# ── Dry run on copies ───────────────────────────────────────────────────────

def _snapshot(path):
    conn = sqlite3.connect(path)
    try:
        return {t: {'columns': core.table_columns(conn, t),
                    'rows': conn.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]}
                for t in core.tables(conn)}
    finally:
        conn.close()


def dry_run(cfg, copy_dir, mods=None):
    """Copy every DB to copy_dir, migrate the copies, report per-DB changes and
    duplicate pre-check results. The originals are never opened for writing."""
    os.makedirs(copy_dir, exist_ok=True)
    report = []
    for src in all_db_paths(cfg.DATA_DIR):
        if not os.path.exists(src):
            continue
        dst = os.path.join(copy_dir, os.path.basename(src))
        backup_mod.online_copy(src, dst)
        before = _snapshot(dst)
        entry = {'db': os.path.basename(src), 'pending': [m.ID for m in pending_for(dst, mods)]}
        try:
            entry['applied'] = migrate_db(dst, mods, os.path.join(copy_dir, 'reports'))
            entry['status'] = 'ok'
        except MigrationError as e:
            entry.update(status=e.code, error=e.message, details=e.details)
        after = _snapshot(dst)
        changes = []
        for t in sorted(set(before) | set(after)):
            if t not in before:
                changes.append(f'+table {t}')
                continue
            if t not in after:
                changes.append(f'-table {t}')
                continue
            for c in after[t]['columns']:
                if c not in before[t]['columns']:
                    changes.append(f'+column {t}.{c}')
            if before[t]['rows'] != after[t]['rows'] and t != 'schema_migrations':
                changes.append(f'rows {t}: {before[t]["rows"]} -> {after[t]["rows"]}')
        entry['changes'] = changes
        entry['schema_diff'] = schema_diff(dst, mods) if entry['status'] == 'ok' else []
        report.append(entry)
    return report
