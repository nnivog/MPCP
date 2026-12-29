"""Backup and all-or-nothing restore (plan 0.9).

A backup is DATA_DIR/backups/<id>/ holding an online-backup copy of master.db
and every department DB plus manifest.json (sha256 and size per file).
Routine and manual backups rotate (keep MPCP_BACKUP_KEEP); pre-migration,
pre-restore and pre-delete backups are pinned and never rotated out.

Restore replaces the whole set or nothing: files are staged as temp copies,
integrity-checked, stale -journal/-wal/-shm files are removed, then renamed into
place; any failure reverses the renames already done from the pre-restore copy.
"""
import datetime
import glob
import hashlib
import json
import os
import shutil
import sqlite3

#: kept through rotation: the only way back from a write that cannot be undone.
#: pre-rescore belongs here for the same reason pre-migration does — it is taken
#: immediately before every stored score is rewritten (tools/rescore.py --apply).
PINNED_KINDS = ('pre-migration', 'pre-restore', 'pre-delete', 'pre-rescore')
LOCK_FILES = ('.app.lock.db', '.migrate.lock.db')
SQLITE_HEADER = b'SQLite format 3\x00'


class BackupError(Exception):
    def __init__(self, code, message, details=None):
        super().__init__(message)
        self.code, self.message, self.details = code, message, details or {}


def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def db_files(data_dir):
    """master.db plus every department DB in data_dir (lock DBs excluded)."""
    out = []
    for p in sorted(glob.glob(os.path.join(data_dir, '*.db'))):
        if os.path.basename(p) in LOCK_FILES:
            continue
        out.append(p)
    return out


def _now_id(kind):
    return datetime.datetime.now().strftime('%Y%m%d-%H%M%S-%f') + '-' + kind


def online_copy(src, dst):
    s = sqlite3.connect(src)
    d = sqlite3.connect(dst)
    try:
        s.backup(d)
    finally:
        d.close()
        s.close()


def create_backup(cfg, kind='manual', note=''):
    os.makedirs(cfg.BACKUP_DIR, exist_ok=True)
    bid = _now_id(kind)
    bdir = os.path.join(cfg.BACKUP_DIR, bid)
    tmp = bdir + '.partial'
    os.makedirs(tmp)
    try:
        files = {}
        for p in db_files(cfg.DATA_DIR):
            name = os.path.basename(p)
            dst = os.path.join(tmp, name)
            online_copy(p, dst)
            files[name] = {'sha256': sha256(dst), 'size': os.path.getsize(dst)}
        manifest = {'id': bid, 'kind': kind, 'note': note, 'pinned': kind in PINNED_KINDS,
                    'created_at': datetime.datetime.now().isoformat(timespec='seconds'),
                    'files': files}
        with open(os.path.join(tmp, 'manifest.json'), 'w') as f:
            json.dump(manifest, f, indent=2)
        os.replace(tmp, bdir)
    except OSError as e:
        shutil.rmtree(tmp, ignore_errors=True)
        free = shutil.disk_usage(cfg.DATA_DIR).free if os.path.exists(cfg.DATA_DIR) else 0
        raise BackupError('backup_failed', f'backup failed: {e}',
                          {'path': bdir, 'free_bytes': free})
    rotate(cfg)
    return manifest


def read_manifest(bdir):
    with open(os.path.join(bdir, 'manifest.json')) as f:
        return json.load(f)


def list_backups(cfg):
    out = []
    if not os.path.isdir(cfg.BACKUP_DIR):
        return out
    for d in sorted(os.listdir(cfg.BACKUP_DIR), reverse=True):
        p = os.path.join(cfg.BACKUP_DIR, d)
        if os.path.isdir(p) and os.path.exists(os.path.join(p, 'manifest.json')):
            m = read_manifest(p)
            m['path'] = p
            out.append(m)
    return out


def rotate(cfg):
    routine = [b for b in list_backups(cfg) if not b.get('pinned')]
    for b in routine[cfg.BACKUP_KEEP:]:
        shutil.rmtree(b['path'], ignore_errors=True)


def verify_dir(bdir, manifest=None):
    """Check every file against the manifest checksum and run integrity_check."""
    m = manifest or read_manifest(bdir)
    problems = []
    for name, meta in m['files'].items():
        p = os.path.join(bdir, name)
        if not os.path.exists(p):
            problems.append(f'{name}: missing')
            continue
        if sha256(p) != meta['sha256']:
            problems.append(f'{name}: checksum mismatch')
            continue
        problems += [f'{name}: {x}' for x in integrity(p)]
    return problems


def integrity(path):
    with open(path, 'rb') as f:
        if f.read(16) != SQLITE_HEADER:
            return ['not an SQLite database']
    c = sqlite3.connect(path)
    try:
        r = c.execute('PRAGMA integrity_check').fetchone()[0]
    except sqlite3.DatabaseError as e:
        return [str(e)]
    finally:
        c.close()
    return [] if r == 'ok' else [r]


def find_backup(cfg, backup_id):
    root = os.path.realpath(cfg.BACKUP_DIR)
    p = os.path.realpath(os.path.join(root, backup_id))
    # the id must name a direct child of BACKUP_DIR, whichever separator it uses
    if os.path.dirname(p) != root or backup_id.startswith('.') or not os.path.isdir(p):
        raise BackupError('backup_not_found', f'backup {backup_id} not found')
    return p


def _remove_sidecars(target):
    for suffix in ('-journal', '-wal', '-shm'):
        p = target + suffix
        if os.path.exists(p):
            os.remove(p)
        if os.path.exists(p):
            raise BackupError('restore_failed', f'could not remove stale {p}')


def swap_in(cfg, src_dir, manifest, fault_at=None):
    """Replace the live DB files with those in src_dir, all or nothing.
    Caller guarantees the app is not serving requests and has taken a
    pre-restore backup. fault_at (test seam): fail on the Nth rename."""
    names = sorted(manifest['files'])
    fault_at = fault_at if fault_at is not None else int(os.environ.get('MPCP_TEST_FAULT_RESTORE_AT', '0') or 0)
    pre = create_backup(cfg, 'pre-restore', note=f'before restoring {manifest.get("id", "staged")}')
    pre_dir = os.path.join(cfg.BACKUP_DIR, pre['id'])
    staged = []
    try:
        for name in names:
            tmp = os.path.join(cfg.DATA_DIR, name + '.restore-tmp')
            shutil.copyfile(os.path.join(src_dir, name), tmp)
            probs = integrity(tmp)
            if probs:
                raise BackupError('restore_failed', f'{name}: {probs[0]}')
            staged.append((name, tmp))
        for name, _ in staged:
            _remove_sidecars(os.path.join(cfg.DATA_DIR, name))
    except Exception:
        for _, tmp in staged:
            if os.path.exists(tmp):
                os.remove(tmp)
        raise
    done = []  # (target, aside or None)
    try:
        for i, (name, tmp) in enumerate(staged, 1):
            if fault_at and i == fault_at:
                raise BackupError('restore_failed', f'injected failure on rename {i}')
            target = os.path.join(cfg.DATA_DIR, name)
            aside = None
            if os.path.exists(target):
                aside = target + '.pre-restore'
                os.replace(target, aside)
            done.append((target, aside))
            os.replace(tmp, target)
    except Exception:
        for target, aside in reversed(done):  # reverse every rename already done, byte-exact
            if aside:
                os.replace(aside, target)
            elif os.path.exists(target):
                os.remove(target)
        for _, tmp in staged:
            if os.path.exists(tmp):
                os.remove(tmp)
        raise
    for _, aside in done:
        if aside and os.path.exists(aside):
            os.remove(aside)
    return pre['id']


def restore(cfg, backup_id, dry_run=False):
    bdir = find_backup(cfg, backup_id)
    m = read_manifest(bdir)
    probs = verify_dir(bdir, m)
    if probs:
        raise BackupError('backup_invalid', 'backup failed verification', {'problems': probs})
    plan = {'backup_id': backup_id, 'files': sorted(m['files']), 'dry_run': dry_run}
    if dry_run:
        return plan
    plan['pre_restore_backup'] = swap_in(cfg, bdir, m)
    return plan


# ── Staged restore (for hosts where the app cannot be stopped from outside) ──

def stage_restore(cfg, uploads):
    """uploads: {filename: bytes} including manifest.json. Verifies size, SQLite
    header and the manifest checksums, then writes DATA_DIR/restore-pending/."""
    max_bytes = cfg.RESTORE_MAX_MB * 1024 * 1024
    if 'manifest.json' not in uploads:
        raise BackupError('restore_rejected', 'manifest.json is required')
    try:
        m = json.loads(uploads['manifest.json'].decode('utf-8'))
        files = m['files']
    except (ValueError, KeyError, UnicodeDecodeError):
        raise BackupError('restore_rejected', 'manifest.json is not a valid backup manifest')
    for name, blob in uploads.items():
        if name == 'manifest.json':
            continue
        if os.path.basename(name) != name or not name.endswith('.db'):
            raise BackupError('restore_rejected', f'{name}: unexpected file name')
        if len(blob) > max_bytes:
            raise BackupError('restore_rejected', f'{name}: larger than {cfg.RESTORE_MAX_MB} MB')
        if not blob.startswith(SQLITE_HEADER):
            raise BackupError('restore_rejected', f'{name}: not an SQLite database')
        if name not in files or hashlib.sha256(blob).hexdigest() != files[name]['sha256']:
            raise BackupError('restore_rejected', f'{name}: checksum does not match the manifest')
    if set(files) - set(uploads):
        raise BackupError('restore_rejected', 'manifest lists files that were not uploaded',
                          {'missing': sorted(set(files) - set(uploads))})
    tmp = cfg.RESTORE_PENDING + '.partial'
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp)
    for name, blob in uploads.items():
        with open(os.path.join(tmp, name), 'wb') as f:
            f.write(blob)
    shutil.rmtree(cfg.RESTORE_PENDING, ignore_errors=True)
    os.replace(tmp, cfg.RESTORE_PENDING)
    return {'staged': sorted(files)}


def apply_pending_restore(cfg):
    """Run at startup before serving. Never retried silently after a failure."""
    if not os.path.isdir(cfg.RESTORE_PENDING):
        return None
    try:
        m = read_manifest(cfg.RESTORE_PENDING)
        probs = verify_dir(cfg.RESTORE_PENDING, m)
        if probs:
            raise BackupError('restore_failed', probs[0])
        pre = swap_in(cfg, cfg.RESTORE_PENDING, m)
        shutil.rmtree(cfg.RESTORE_PENDING, ignore_errors=True)
        return {'status': 'restored', 'pre_restore_backup': pre}
    except Exception as e:
        ts = datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
        failed = os.path.join(cfg.DATA_DIR, f'restore-failed-{ts}')
        os.replace(cfg.RESTORE_PENDING, failed)
        with open(os.path.join(failed, 'error.txt'), 'w') as f:
            f.write(str(e) + '\n')
        return {'status': 'restore_failed', 'reason': str(e), 'folder': failed}


def last_restore_failure(cfg):
    dirs = sorted(glob.glob(os.path.join(cfg.DATA_DIR, 'restore-failed-*')))
    if not dirs:
        return None
    try:
        reason = open(os.path.join(dirs[-1], 'error.txt')).read().strip()
    except OSError:
        reason = ''
    return {'folder': os.path.basename(dirs[-1]), 'reason': reason}
