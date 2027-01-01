"""Backup and all-or-nothing restore (plan 0.9).

A backup is DATA_DIR/backups/<id>/ holding an online-backup copy of master.db
and every department DB plus manifest.json (sha256 and size per file), and —
since evidence (MPCP_WORKFLOW_POLICY.md 3.7) — evidence.zip, the whole evidence
tree in one archive with its own checksum in the manifest.

Evidence is a **directory**, which the all-or-nothing restore had to learn: it
is staged by extracting beside the live tree, swapped in with the same rename
that moves a database into place, and reversed the same way. A backup that
carries no archive at all predates the feature and leaves the live tree alone —
it cannot speak about evidence, and silently deleting files it never saw would
be the opposite of a restore.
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
import zipfile

#: kept through rotation: the only way back from a write that cannot be undone.
#: pre-rescore belongs here for the same reason pre-migration does — it is taken
#: immediately before every stored score is rewritten (tools/rescore.py --apply).
PINNED_KINDS = ('pre-migration', 'pre-restore', 'pre-delete', 'pre-rescore')
LOCK_FILES = ('.app.lock.db', '.migrate.lock.db')
#: the evidence tree, archived whole. The manifest keeps it out of `files`,
#: which means "SQLite databases to swap": it is neither, and a restore that
#: ran integrity_check over a zip would simply refuse itself.
EVIDENCE_ARCHIVE = 'evidence.zip'
EVIDENCE_DIRNAME = 'evidence'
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


def evidence_dir(cfg):
    return getattr(cfg, 'EVIDENCE_DIR', None) or os.path.join(cfg.DATA_DIR, EVIDENCE_DIRNAME)


def archive_evidence(cfg, dst):
    """Zip the evidence tree into dst; returns the file count, or None when there
    is no tree at all.

    An **empty** tree still produces an archive, because "this backup was taken
    when nothing was attached" and "this backup predates evidence" must not look
    the same to a restore: the first should empty the tree, the second must not
    touch it.
    """
    root = evidence_dir(cfg)
    if not os.path.isdir(root):
        return None
    names = []
    for base, _dirs, files in os.walk(root):
        for n in files:
            full = os.path.join(base, n)
            names.append((full, os.path.relpath(full, root).replace(os.sep, '/')))
    names.sort(key=lambda t: t[1])
    with zipfile.ZipFile(dst, 'w', zipfile.ZIP_DEFLATED) as z:
        for full, name in names:
            z.write(full, name)
    return len(names)


def _zip_members(z):
    """The entries of an evidence archive, refusing any that is not a plain
    relative path.

    A staged restore is uploaded, so this archive is untrusted input: an entry
    named `../../app.py` would otherwise be written wherever it asked. An unsafe
    entry rejects the whole restore rather than being skipped — an archive that
    cannot be trusted whole cannot be trusted in part.
    """
    out = []
    for info in z.infolist():
        if info.is_dir():
            continue
        parts = info.filename.replace('\\', '/').split('/')
        if info.filename.startswith('/') or ':' in parts[0] or any(p in ('..', '') for p in parts):
            raise BackupError('restore_rejected',
                              f'{info.filename}: unsafe path in the evidence archive')
        out.append(info)
    return out


def extract_evidence(src_zip, dest):
    """Extract an evidence archive into a directory we chose, checked entry by
    entry. The caller swaps `dest` into place; nothing is written live here."""
    os.makedirs(dest, exist_ok=True)
    with zipfile.ZipFile(src_zip) as z:
        members = _zip_members(z)
        bad = z.testzip()
        if bad:
            raise BackupError('restore_failed', f'{bad}: corrupt entry in the evidence archive')
        for info in members:
            target = os.path.join(dest, *info.filename.replace('\\', '/').split('/'))
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with z.open(info) as sf, open(target, 'wb') as df:
                shutil.copyfileobj(sf, df)
    return dest


def _now_id(kind, now=None):
    return (now or datetime.datetime.now()).strftime('%Y%m%d-%H%M%S-%f') + '-' + kind


def online_copy(src, dst):
    s = sqlite3.connect(src)
    d = sqlite3.connect(dst)
    try:
        s.backup(d)
    finally:
        d.close()
        s.close()


def create_backup(cfg, kind='manual', note='', now=None):
    """`now` fixes the one instant this backup is stamped with, in its id and in
    its manifest. It used to read the clock twice here and a third time in the
    caller that decided the backup was due: a backup begun at 23:59:59 was filed
    under tomorrow, and `daily_due` then saw tomorrow as already done and skipped
    it — the one thing the date-keyed schedule exists to prevent."""
    os.makedirs(cfg.BACKUP_DIR, exist_ok=True)
    now = now or datetime.datetime.now()
    bid = _now_id(kind, now)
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
                    'created_at': now.isoformat(timespec='seconds'),
                    'files': files}
        arc = os.path.join(tmp, EVIDENCE_ARCHIVE)
        count = archive_evidence(cfg, arc)
        if count is not None:
            manifest['evidence'] = {'archive': EVIDENCE_ARCHIVE, 'files': count,
                                    'sha256': sha256(arc), 'size': os.path.getsize(arc)}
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


#: a scheduled backup is an ordinary one: it rotates with the rest, because 30
#: nights of history is the point and a pinned daily would never be let go
DAILY = 'daily'


def daily_due(now, existing, at):
    """Whether today's scheduled backup still has to be taken.

    Keyed on the **date**, not on an interval since the last run, so a restart
    cannot skip a day and a long uptime cannot drift. A clock time the app was
    not running for is taken at the next opportunity rather than missed: the
    promise is that a day has a backup, not that it was made at 02:00 sharp.
    """
    if not at:
        return False
    if now.strftime('%H:%M') < at:
        return False
    today = now.date().isoformat()
    return not any(b.get('kind') == DAILY and (b.get('created_at') or '')[:10] == today
                   for b in existing)


def run_daily(cfg, now=None):
    """Take today's scheduled backup if it is due; return the manifest or None.

    Safe to call as often as you like: it is the date check above that decides,
    so a minute-by-minute caller takes exactly one backup a day.
    """
    now = now or datetime.datetime.now()
    if not daily_due(now, list_backups(cfg), getattr(cfg, 'BACKUP_DAILY_AT', '')):
        return None
    return create_backup(cfg, DAILY, note=f'scheduled {cfg.BACKUP_DAILY_AT}', now=now)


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
    ev = m.get('evidence')
    if ev:
        # checksummed like everything else, but it is a zip: integrity() would
        # reject it for not being an SQLite database, which it never claimed to be
        p = os.path.join(bdir, ev['archive'])
        if not os.path.exists(p):
            problems.append(f"{ev['archive']}: missing")
        elif sha256(p) != ev['sha256']:
            problems.append(f"{ev['archive']}: checksum mismatch")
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
    ev_tmp = None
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
        if manifest.get('evidence'):
            # extracted beside the live tree, never over it: the swap below is
            # what makes it visible, and it is reversible like every other one
            ev_tmp = os.path.join(cfg.DATA_DIR, EVIDENCE_DIRNAME + '.restore-tmp')
            shutil.rmtree(ev_tmp, ignore_errors=True)
            extract_evidence(os.path.join(src_dir, manifest['evidence']['archive']), ev_tmp)
    except Exception:
        for _, tmp in staged:
            if os.path.exists(tmp):
                os.remove(tmp)
        if ev_tmp:
            shutil.rmtree(ev_tmp, ignore_errors=True)
        raise
    done = []  # (target, aside or None, is_dir)
    try:
        for i, (name, tmp) in enumerate(staged, 1):
            if fault_at and i == fault_at:
                raise BackupError('restore_failed', f'injected failure on rename {i}')
            target = os.path.join(cfg.DATA_DIR, name)
            aside = None
            if os.path.exists(target):
                aside = target + '.pre-restore'
                os.replace(target, aside)
            done.append((target, aside, False))
            os.replace(tmp, target)
        if ev_tmp:
            target = os.path.join(cfg.DATA_DIR, EVIDENCE_DIRNAME)
            aside = None
            if os.path.exists(target):
                aside = target + '.pre-restore'
                shutil.rmtree(aside, ignore_errors=True)
                os.replace(target, aside)
            done.append((target, aside, True))
            os.replace(ev_tmp, target)
    except Exception:
        for target, aside, is_dir in reversed(done):  # reverse every rename already done
            if aside:
                # a directory rename needs its destination clear; a file rename
                # overwrites, which is why only this branch has to make room
                if is_dir and os.path.exists(target):
                    shutil.rmtree(target, ignore_errors=True)
                os.replace(aside, target)
            elif os.path.exists(target):
                shutil.rmtree(target, ignore_errors=True) if is_dir else os.remove(target)
        for _, tmp in staged:
            if os.path.exists(tmp):
                os.remove(tmp)
        if ev_tmp:
            shutil.rmtree(ev_tmp, ignore_errors=True)
        raise
    for _, aside, is_dir in done:
        if aside and os.path.exists(aside):
            shutil.rmtree(aside, ignore_errors=True) if is_dir else os.remove(aside)
    return pre['id']


def restore(cfg, backup_id, dry_run=False):
    bdir = find_backup(cfg, backup_id)
    m = read_manifest(bdir)
    probs = verify_dir(bdir, m)
    if probs:
        raise BackupError('backup_invalid', 'backup failed verification', {'problems': probs})
    plan = {'backup_id': backup_id, 'files': sorted(m['files']), 'dry_run': dry_run,
            # a restore replaces the evidence tree too, and an operator about to
            # do something irreversible is told what it reaches
            'evidence_files': (m.get('evidence') or {}).get('files')}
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
    ev = m.get('evidence') or {}
    for name, blob in uploads.items():
        if name == 'manifest.json':
            continue
        if name == ev.get('archive'):
            if len(blob) > max_bytes:
                raise BackupError('restore_rejected',
                                  f'{name}: larger than {cfg.RESTORE_MAX_MB} MB')
            if hashlib.sha256(blob).hexdigest() != ev['sha256']:
                raise BackupError('restore_rejected',
                                  f'{name}: checksum does not match the manifest')
            continue
        if os.path.basename(name) != name or not name.endswith('.db'):
            raise BackupError('restore_rejected', f'{name}: unexpected file name')
        if len(blob) > max_bytes:
            raise BackupError('restore_rejected', f'{name}: larger than {cfg.RESTORE_MAX_MB} MB')
        if not blob.startswith(SQLITE_HEADER):
            raise BackupError('restore_rejected', f'{name}: not an SQLite database')
        if name not in files or hashlib.sha256(blob).hexdigest() != files[name]['sha256']:
            raise BackupError('restore_rejected', f'{name}: checksum does not match the manifest')
    want = set(files) | ({ev['archive']} if ev else set())
    if want - set(uploads):
        raise BackupError('restore_rejected', 'manifest lists files that were not uploaded',
                          {'missing': sorted(want - set(uploads))})
    tmp = cfg.RESTORE_PENDING + '.partial'
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp)
    for name, blob in uploads.items():
        with open(os.path.join(tmp, name), 'wb') as f:
            f.write(blob)
    shutil.rmtree(cfg.RESTORE_PENDING, ignore_errors=True)
    os.replace(tmp, cfg.RESTORE_PENDING)
    return {'staged': sorted(want)}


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
