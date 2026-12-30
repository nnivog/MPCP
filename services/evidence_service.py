"""Evidence on a result: where the bytes go, and what is allowed in.

`MPCP_WORKFLOW_POLICY.md` 3.7, OD-W6 **(a)**: optional on any result, required on
none. A reviewer who wants evidence sends the result back asking for it, so
nothing here ever blocks a write.

Three rules live here and nowhere else, because each of them is a way to lose or
leak data if a second copy drifts:

* **The file is never stored under the name a person gave it.** The name they
  typed is kept in the row and shown back to them; on disk a file is a random
  hex name with a checked extension. A path cannot traverse, collide or carry a
  surprising encoding if it was never built from untrusted text.
* **The extension is a whitelist, and the bytes are served as an attachment.**
  An uploaded `.svg` or `.html` rendered inline is a cross-site scripting hole in
  an internal tool; `Content-Disposition: attachment` with `nosniff` is what
  makes an arbitrary upload safe to hand back.
* **Nothing is written to the database until the bytes are on disk and hashed.**
  A row pointing at a file that is not there is worse than no row.
"""
import datetime
import hashlib
import os
import secrets

from services.errors import ApiError

#: what a person may attach. Deliberately short: a memo, a sheet, a picture of a
#: signed form. Anything executable, or anything a browser would render as a
#: document with script in it, is not on it.
ALLOWED = {
    '.pdf': 'application/pdf',
    '.png': 'image/png',
    '.jpg': 'image/jpeg',
    '.jpeg': 'image/jpeg',
    '.webp': 'image/webp',
    '.gif': 'image/gif',
    '.txt': 'text/plain',
    '.csv': 'text/csv',
    '.xlsx': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    '.xls': 'application/vnd.ms-excel',
    '.docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
    '.doc': 'application/msword',
    '.msg': 'application/vnd.ms-outlook',
}


def ext_of(filename):
    """The extension of an uploaded name, lowercased, or '' if it has none."""
    return os.path.splitext(str(filename or '').strip())[1].lower()


def check_name(filename):
    """The extension this upload will be stored with, or raise.

    The name itself is never used to build a path, so this checks what the file
    *is*, not whether its name is safe to write.
    """
    name = str(filename or '').strip()
    if not name:
        raise ApiError('bad_request', 'The upload has no file name')
    ext = ext_of(name)
    if ext not in ALLOWED:
        raise ApiError('evidence_type', f'{ext or "A file with no extension"} is not an accepted '
                       'kind of evidence', extension=ext, allowed=sorted(ALLOWED))
    return ext


def dir_for(cfg, dept_code, perf_id):
    """Where one result's evidence lives. Both parts come from our own ids."""
    safe_dept = ''.join(c for c in str(dept_code or '') if c.isalnum() or c in '-_')
    safe_perf = ''.join(c for c in str(perf_id or '') if c.isalnum() or c in '-_')
    if not safe_dept or not safe_perf:
        raise ApiError('bad_request', 'Evidence needs a department and a result')
    return os.path.join(cfg.EVIDENCE_DIR, safe_dept, safe_perf)


def save(cfg, db, dept_code, perf_id, stream, filename, actor, now=None):
    """Write the bytes, then the row. Returns the row as a dict.

    The size limit is enforced while reading rather than from the declared
    length, because a declared length is a claim by the client. Flask's own
    MAX_CONTENT_LENGTH is the outer bound; this is the one a person is told
    about, and it is the smaller of the two.
    """
    ext = check_name(filename)
    limit = int(cfg.EVIDENCE_MAX_MB) * 1024 * 1024
    folder = dir_for(cfg, dept_code, perf_id)
    os.makedirs(folder, exist_ok=True)
    stored = secrets.token_hex(16) + ext
    path = os.path.join(folder, stored)
    digest, size = hashlib.sha256(), 0
    try:
        with open(path, 'wb') as out:
            while True:
                chunk = stream.read(1 << 20)
                if not chunk:
                    break
                size += len(chunk)
                if size > limit:
                    raise ApiError('evidence_too_large',
                                   f'Evidence must be {cfg.EVIDENCE_MAX_MB} MB or less',
                                   limit_mb=cfg.EVIDENCE_MAX_MB)
                digest.update(chunk)
                out.write(chunk)
        if not size:
            raise ApiError('bad_request', 'The uploaded file is empty')
    except Exception:
        if os.path.exists(path):
            os.remove(path)     # no row is written, so no file is left behind either
        raise
    row = {'id': secrets.token_hex(8), 'perf_id': str(perf_id),
           'filename': os.path.basename(str(filename).strip())[:200], 'stored': stored,
           'size': size, 'sha256': digest.hexdigest(), 'content_type': ALLOWED[ext],
           'uploaded_by': str(actor or ''),
           'uploaded_at': now or datetime.datetime.now().isoformat(timespec='seconds')}
    db.execute('INSERT INTO evidence(id,perf_id,filename,stored,size,sha256,content_type,'
               'uploaded_by,uploaded_at) VALUES(:id,:perf_id,:filename,:stored,:size,:sha256,'
               ':content_type,:uploaded_by,:uploaded_at)', row)
    return row


def listing(cfg, db, dept_code, perf_ids):
    """Live evidence for these results, newest first, with whether the file is
    still on disk: a row whose bytes have gone is reported, never hidden."""
    if not perf_ids:
        return {}
    rows = db.execute(
        'SELECT * FROM evidence WHERE deleted_at IS NULL AND perf_id IN (%s) '
        'ORDER BY uploaded_at DESC' % ','.join('?' * len(perf_ids)), list(perf_ids)).fetchall()
    out = {}
    for r in rows:
        d = {k: r[k] for k in ('id', 'perf_id', 'filename', 'size', 'content_type',
                               'uploaded_by', 'uploaded_at')}
        d['present'] = os.path.exists(os.path.join(dir_for(cfg, dept_code, r['perf_id']),
                                                   r['stored']))
        out.setdefault(r['perf_id'], []).append(d)
    return out


def find(db, eid):
    row = db.execute('SELECT * FROM evidence WHERE id=? AND deleted_at IS NULL',
                     (str(eid),)).fetchone()
    if not row:
        raise ApiError('not_found', f'Evidence {eid} not found')
    return row


def path_of(cfg, dept_code, row):
    return os.path.join(dir_for(cfg, dept_code, row['perf_id']), row['stored'])


def remove(cfg, db, dept_code, row, actor, now=None):
    """Delete the bytes and mark the row. The row stays: that a file was attached
    and then removed is part of the record even when the bytes are gone."""
    path = path_of(cfg, dept_code, row)
    if os.path.exists(path):
        os.remove(path)
    db.execute('UPDATE evidence SET deleted_at=?, deleted_by=? WHERE id=?',
               (now or datetime.datetime.now().isoformat(timespec='seconds'),
                str(actor or ''), row['id']))
