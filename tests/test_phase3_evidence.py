"""Phase 3c-2: evidence on a result, and the backup that has to carry it.

`MPCP_WORKFLOW_POLICY.md` 3.7, OD-W6 **(a)**: optional on any result, required
on none. The policy also says evidence is "covered by the backup
`database/backup.py` already takes" — which was not true, because that module
copied the SQLite files and nothing else. Most of this file is about making it
true without weakening the all-or-nothing restore.
"""
import io
import json
import os
import zipfile

import pytest

from conftest import A, DATA, dept_db, login
from database import backup
from services import evidence_service as ev

ENTRY = {'date': '2026-11-10', 'emp_code': 'A-002', 'cp_ref': 'A-CP-1',
         'total': 10, 'compliant': 9, 'actual_val': 91.2}


def _result(c):
    return c.post('/api/perf/quick', json=ENTRY).get_json()['id']


def _upload(c, pid, name='memo.pdf', body=b'%PDF-1.4 evidence'):
    return c.c.post(f'/api/perf/{pid}/evidence',
                    data={'file': (io.BytesIO(body), name)},
                    headers={'X-CSRF-Token': c.csrf, 'X-Requested-With': 'XMLHttpRequest'},
                    content_type='multipart/form-data')


def _on_disk():
    out = []
    for base, _dirs, names in os.walk(A.CFG.EVIDENCE_DIR):
        out += [os.path.join(base, n) for n in names]
    return out


# ── attaching, reading back, removing ───────────────────────────────────────

def test_a_file_is_attached_read_back_and_never_stored_under_its_own_name(env):
    h = login('heada')
    pid = _result(h)
    r = _upload(h, pid, 'August memo.pdf')
    assert r.status_code == 200
    one = r.get_json()
    assert one['filename'] == 'August memo.pdf' and one['size'] == len(b'%PDF-1.4 evidence')
    assert 'stored' not in one, 'the name on disk is ours and is nobody else\u2019s business'
    paths = _on_disk()
    assert len(paths) == 1 and 'August' not in os.path.basename(paths[0]), \
        'a path built from untrusted text is a path that can traverse'
    assert os.path.basename(paths[0]).endswith('.pdf')
    listed = h.get(f'/api/perf/{pid}/evidence').get_json()
    assert [(e['filename'], e['present']) for e in listed] == [('August memo.pdf', True)]
    got = h.get(f"/api/evidence/{one['id']}")
    assert got.data == b'%PDF-1.4 evidence'
    assert 'attachment' in got.headers['Content-Disposition']
    assert got.headers['X-Content-Type-Options'] == 'nosniff', \
        'an uploaded document rendered in our origin is a scripting hole'


def test_a_kind_of_file_that_is_not_evidence_is_refused_and_leaves_nothing(env):
    h = login('heada')
    pid = _result(h)
    for name in ('payload.svg', 'page.html', 'tool.exe', 'noextension'):
        r = _upload(h, pid, name)
        assert r.status_code == 400 and r.get_json()['code'] == 'evidence_type', name
    assert _on_disk() == [], 'a refused upload leaves no bytes behind'


def test_an_upload_over_the_limit_is_refused_by_what_was_read_not_what_was_claimed(env):
    h = login('heada')
    pid = _result(h)
    big = b'%PDF' + b'0' * (A.CFG.EVIDENCE_MAX_MB * 1024 * 1024 + 1)
    r = _upload(h, pid, 'huge.pdf', big)
    assert r.status_code == 413 and r.get_json()['code'] == 'evidence_too_large'
    assert _on_disk() == [], 'the partial write is removed with the row that was never made'
    assert _upload(h, pid, 'empty.pdf', b'').status_code == 400


def test_evidence_is_removed_with_its_bytes_and_leaves_the_record_behind(env):
    h = login('heada')
    pid = _result(h)
    eid = _upload(h, pid).get_json()['id']
    assert h.delete(f'/api/evidence/{eid}', json={'reason': 'wrong file'}).status_code == 200
    assert _on_disk() == [] and h.get(f'/api/perf/{pid}/evidence').get_json() == []
    d = dept_db('demo_a')
    row = d.execute('SELECT filename, deleted_at, deleted_by FROM evidence WHERE id=?',
                    (eid,)).fetchone()
    d.close()
    assert row['filename'] == 'memo.pdf' and row['deleted_at'] and row['deleted_by'] == 'Head A'
    assert h.get(f'/api/evidence/{eid}').status_code == 404


def test_evidence_goes_on_your_own_result_and_a_colleague_cannot_see_it(env):
    """OD6 hides a colleague's result from a staff user entirely, so there is
    nothing to attach to; a head may attach to anyone's, holding perf.edit."""
    h = login('heada')
    pid = _result(h)                      # A-002's result, filed by the head
    _upload(h, pid)
    other = login('staffa2')              # A-003
    assert other.get(f'/api/perf/{pid}/evidence').status_code == 404
    assert _upload(other, pid).status_code == 404
    assert login('staffa').get(f'/api/perf/{pid}/evidence').get_json()[0]['filename'] == 'memo.pdf'


def test_a_locked_year_refuses_an_attachment_but_not_a_read(env):
    h = login('heada')
    pid = _result(h)
    eid = _upload(h, pid).get_json()['id']
    adm = login('admin_demo', dept='demo_a')
    assert adm.post('/api/cache/2083-84/lock',
                    json={'reason': 'year end', 'locked': True}).get_json()['locked']
    assert _upload(h, pid, 'second.pdf').get_json()['code'] == 'fy_locked'
    assert h.get(f'/api/evidence/{eid}').status_code == 200, 'reading is never locked'


# ── the backup has to carry it (the real work in this checkpoint) ───────────

def test_a_backup_carries_the_evidence_tree_with_its_own_checksum(env):
    h = login('heada')
    _upload(h, _result(h))
    b = backup.create_backup(A.CFG, 'manual')
    bdir = os.path.join(A.CFG.BACKUP_DIR, b['id'])
    assert b['evidence']['files'] == 1 and b['evidence']['archive'] == backup.EVIDENCE_ARCHIVE
    assert backup.verify_dir(bdir) == []
    with open(os.path.join(bdir, backup.EVIDENCE_ARCHIVE), 'r+b') as f:
        f.seek(0)
        f.write(b'XX')
    assert any('checksum' in p for p in backup.verify_dir(bdir)), \
        'the archive is checked like everything else'


def test_a_restore_puts_the_evidence_tree_back_as_it_was(env):
    h = login('heada')
    pid = _result(h)
    first = _upload(h, pid, 'first.pdf', b'%PDF-first').get_json()['id']
    b = backup.create_backup(A.CFG, 'manual')
    h.delete(f'/api/evidence/{first}', json={'reason': 'replacing it'})
    _upload(h, pid, 'second.pdf', b'%PDF-second')
    assert [e['filename'] for e in h.get(f'/api/perf/{pid}/evidence').get_json()] == ['second.pdf']
    bdir = os.path.join(A.CFG.BACKUP_DIR, b['id'])
    backup.swap_in(A.CFG, bdir, backup.read_manifest(bdir))
    back = h.get(f'/api/perf/{pid}/evidence').get_json()
    assert [e['filename'] for e in back] == ['first.pdf'], 'the row came back with the database'
    assert h.get(f"/api/evidence/{back[0]['id']}").data == b'%PDF-first', 'and so did the bytes'
    assert len(_on_disk()) == 1, 'the file attached after the backup is gone with it'


def test_a_backup_that_predates_evidence_leaves_the_live_tree_alone(env):
    """It cannot speak about evidence, and deleting files it never saw would be
    the opposite of a restore."""
    h = login('heada')
    pid = _result(h)
    _upload(h, pid, 'keep.pdf', b'%PDF-keep')
    b = backup.create_backup(A.CFG, 'manual')
    bdir = os.path.join(A.CFG.BACKUP_DIR, b['id'])
    m = backup.read_manifest(bdir)
    m.pop('evidence')
    os.remove(os.path.join(bdir, backup.EVIDENCE_ARCHIVE))
    with open(os.path.join(bdir, 'manifest.json'), 'w') as f:
        json.dump(m, f)
    backup.swap_in(A.CFG, bdir, m)
    assert len(_on_disk()) == 1
    assert h.get(f'/api/perf/{pid}/evidence').get_json()[0]['filename'] == 'keep.pdf'


def test_an_evidence_archive_that_escapes_its_directory_is_rejected(env):
    """A staged restore is uploaded, so this archive is untrusted input."""
    arc = os.path.join(DATA, 'evil.zip')
    for name in ('../escaped.txt', '/abs.txt', 'a/../../b.txt'):
        with zipfile.ZipFile(arc, 'w') as z:
            z.writestr(name, 'x')
        with pytest.raises(backup.BackupError) as e:
            backup.extract_evidence(arc, os.path.join(DATA, 'extract-here'))
        assert 'unsafe path' in e.value.message, name
    assert not os.path.exists(os.path.join(DATA, 'escaped.txt'))


def test_a_staged_restore_accepts_the_archive_and_checks_it(env):
    h = login('heada')
    _upload(h, _result(h))
    b = backup.create_backup(A.CFG, 'manual')
    bdir = os.path.join(A.CFG.BACKUP_DIR, b['id'])
    files = {n: open(os.path.join(bdir, n), 'rb').read() for n in os.listdir(bdir)}
    assert backup.EVIDENCE_ARCHIVE in backup.stage_restore(A.CFG, files)['staged']
    tampered = dict(files)
    tampered[backup.EVIDENCE_ARCHIVE] = files[backup.EVIDENCE_ARCHIVE] + b'\x00'
    with pytest.raises(backup.BackupError) as e:
        backup.stage_restore(A.CFG, tampered)
    assert 'checksum' in e.value.message
    short = {k: v for k, v in files.items() if k != backup.EVIDENCE_ARCHIVE}
    with pytest.raises(backup.BackupError) as e:
        backup.stage_restore(A.CFG, short)
    assert backup.EVIDENCE_ARCHIVE in e.value.details['missing']


def test_the_accepted_kinds_are_a_whitelist_not_a_blacklist(env):
    assert '.svg' not in ev.ALLOWED and '.html' not in ev.ALLOWED and '.exe' not in ev.ALLOWED
    assert ev.check_name('a.PDF') == '.pdf', 'the extension is matched case-insensitively'
