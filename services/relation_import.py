"""Relationship uploads: CP/MP ownership and employee links (MPCP_DATA_MANAGEMENT_PLAN.md B.1, B.2 rule 6,
DM-2, C.10 E20). Called by master_import for the 'ownership' and 'emp_links' kinds.

ownership rows:  Item_Type (CP|MP), Item_Ref, Emp_Code, Action (add|remove; default add),
                 Valid_From (YYYY-MM-DD, optional: back-dates the open ownership), Primary (Y|N, optional)
emp_links rows:  Emp_Code, Link_Type (Location|Sector|Role), Code, Action (add|remove), Primary (Y|N)

* Owners are written to both legacy tables reconcile() reads ({k}_owners and emp_{k}s,
  E20); reconcile() then opens or closes the effective-dated assignments in the same
  transaction, so effective-dated history is never rewritten.
* Valid_From may only move an open ownership earlier, and never into an interval the
  same employee already held for that item (co-owners are allowed).
* At most one primary owner per item, one primary location and one primary sector per employee.
"""
import datetime
import json

from services import assignment_service as asg
from services import calendar_service as cal
from services.errors import ApiError

ITEM = {'CP': ('cp', 'cps'), 'MP': ('mp', 'mps')}
LINK = {'LOCATION': ('emp_locations', 'loc_id', 'locations', True), 'SECTOR': ('emp_sectors', 'sector_id', 'sectors', True),
        'ROLE': ('emp_roles', 'role_id', 'roles', False)}


def _yn(v):
    if v is None:
        return None
    v = v.strip().upper()
    if v in ('Y', 'YES', '1', 'TRUE'):
        return True
    if v in ('N', 'NO', '0', 'FALSE'):
        return False
    raise ValueError(f"Primary must be Y or N, got '{v}'")


def _maps(db):
    m = {'emp': {r[1].upper(): r[0] for r in db.execute(
        'SELECT id, emp_code FROM main.employees WHERE deleted_at IS NULL AND emp_code IS NOT NULL')}}
    for t in ('cps', 'mps'):
        m[t] = {r[1].upper(): r[0] for r in db.execute(f'SELECT id, ref FROM main.{t} WHERE deleted_at IS NULL')}
    for t in ('locations', 'sectors', 'roles'):
        m[t] = {str(r[1]).upper(): r[0] for r in db.execute(f'SELECT id, code FROM main.{t}')}
    return m


def key_of(kind, rec):
    if kind == 'ownership':
        return '|'.join(((rec.get('Item_Type') or '').upper(), (rec.get('Item_Ref') or '').upper(),
                         (rec.get('Emp_Code') or '').upper()))
    return (rec.get('Link_Type') or '').upper() + '|' + (rec.get('Emp_Code') or '').upper() + '|' + \
        (rec.get('Code') or '').upper()


def _open_asg(db, k, item_id, emp_id):
    return db.execute(f"SELECT id, valid_from, is_primary FROM main.{k}_assignments WHERE {k}_id=? AND emp_id=? "
                      "AND responsibility='owner' AND valid_to IS NULL ORDER BY valid_from DESC LIMIT 1",
                      (item_id, emp_id)).fetchone()


def _is_owner(db, k, item_id, emp_id):
    return db.execute(f'SELECT 1 FROM main.{k}_owners WHERE {k}_id=? AND emp_id=? UNION '
                      f'SELECT 1 FROM main.emp_{k}s WHERE {k}_id=? AND emp_id=?',
                      (item_id, emp_id, item_id, emp_id)).fetchone() is not None


def _overlap(db, k, item_id, emp_id, new_from, current_from, exclude_id=None):
    return db.execute(f"SELECT valid_from, valid_to FROM main.{k}_assignments WHERE {k}_id=? AND emp_id=? "
                      "AND responsibility='owner' AND id<>? AND COALESCE(valid_to,'9999-12-31') >= ? AND valid_from < ?",
                      (item_id, emp_id, exclude_id or -1, new_from, current_from)).fetchone()


def classify(db, kind, rows, keys_count):
    m = _maps(db)
    entries, counts = [], {}

    def add(e):
        entries.append(e)
        counts[e['outcome']] = counts.get(e['outcome'], 0) + 1

    for n, rec in rows:
        key = key_of(kind, rec)
        base = {'row_no': n, 'key': key, 'values': rec}
        if keys_count.get(key, 0) > 1:
            add(dict(base, outcome='duplicate', reason='the same link appears more than once in this file'))
            continue
        try:
            action = (rec.get('Action') or 'add').strip().lower()
            if action not in ('add', 'remove'):
                raise ValueError(f"Action must be add or remove, got '{action}'")
            primary = _yn(rec.get('Primary'))
            emp = m['emp'].get((rec.get('Emp_Code') or '').upper())
            if not emp:
                raise ValueError(f"unknown employee {rec.get('Emp_Code') or '(blank)'}")
            if kind == 'ownership':
                e = _classify_owner(db, m, rec, emp, action, primary)
            else:
                e = _classify_link(db, m, rec, emp, action, primary)
        except ValueError as err:
            add(dict(base, outcome='rejected', reason=str(err)))
            continue
        except ApiError as err:
            add(dict(base, outcome='rejected', reason=err.detail))
            continue
        add(dict(base, **e))
    return entries, counts


def _classify_owner(db, m, rec, emp, action, primary):
    typ = (rec.get('Item_Type') or '').strip().upper()
    if typ not in ITEM:
        raise ValueError(f"Item_Type must be CP or MP, got '{typ}'")
    k, table = ITEM[typ]
    item = m[table].get((rec.get('Item_Ref') or '').upper())
    if not item:
        raise ValueError(f"unknown {typ} {rec.get('Item_Ref') or '(blank)'}")
    vf = rec.get('Valid_From')
    if vf:
        vf = cal.parse_ad(vf).isoformat()
    present = _is_owner(db, k, item, emp)
    op = {'k': k, 'item_id': item, 'emp_id': emp}
    if action == 'remove':
        if vf or primary:
            raise ValueError('Valid_From and Primary apply only to add')
        return {'outcome': 'updated', 'op': dict(op, remove=True), 'reason': 'remove owner'} if present else \
            {'outcome': 'unchanged'}
    a = _open_asg(db, k, item, emp) if present else None
    today = datetime.date.today().isoformat()
    if vf:
        current = a['valid_from'] if a else today
        if vf >= current:
            if not a:
                raise ValueError('Valid_From for a new owner must be before today (it back-dates the ownership)')
            vf = None   # not earlier: nothing to back-date
        else:
            clash = _overlap(db, k, item, emp, vf, current, a['id'] if a else None)
            if clash:
                raise ValueError(f"Valid_From {vf} overlaps an earlier ownership ({clash['valid_from']} to "
                                 f"{clash['valid_to']}) of the same employee")
    if not present:
        return {'outcome': 'new', 'op': dict(op, valid_from=vf, primary=primary)}
    change = {}
    if vf:
        change['valid_from'] = vf
    if primary is not None and bool(a and a['is_primary']) != primary:
        change['primary'] = primary
    if not change:
        return {'outcome': 'unchanged'}
    return {'outcome': 'updated', 'op': dict(op, **change), 'reason': ', '.join(change)}


def _classify_link(db, m, rec, emp, action, primary):
    typ = (rec.get('Link_Type') or '').strip().upper()
    if typ not in LINK:
        raise ValueError(f"Link_Type must be Location, Sector or Role, got '{typ}'")
    table, col, master, has_primary = LINK[typ]
    target = m[master].get((rec.get('Code') or '').upper())
    if not target:
        raise ValueError(f"unknown {typ.lower()} {rec.get('Code') or '(blank)'}")
    if primary is not None and not has_primary:
        raise ValueError('Primary applies to Location and Sector links only')
    row = db.execute(f'SELECT * FROM main.{table} WHERE emp_id=? AND {col}=?', (emp, target)).fetchone()
    op = {'table': table, 'col': col, 'emp_id': emp, 'target': target}
    if action == 'remove':
        return {'outcome': 'updated', 'op': dict(op, remove=True), 'reason': 'remove link'} if row else \
            {'outcome': 'unchanged'}
    if not row:
        return {'outcome': 'new', 'op': dict(op, primary=primary)}
    if primary is not None and bool(row['is_primary']) != primary:
        return {'outcome': 'updated', 'op': dict(op, primary=primary), 'reason': 'primary'}
    return {'outcome': 'unchanged'}


def _primary_owner(db, k, item_id):
    r = db.execute(f"SELECT emp_id FROM main.{k}_assignments WHERE {k}_id=? AND responsibility='owner' "
                   "AND valid_to IS NULL AND is_primary=1", (item_id,)).fetchone()
    return r[0] if r else None


def _set_primary_owner(db, k, item_id, emp_id):
    db.execute(f"UPDATE main.{k}_assignments SET is_primary=0 WHERE {k}_id=? AND valid_to IS NULL", (item_id,))
    if emp_id:
        db.execute(f"UPDATE main.{k}_assignments SET is_primary=1 WHERE {k}_id=? AND emp_id=? AND valid_to IS NULL "
                   "AND responsibility='owner'", (item_id, emp_id))


def set_primary_owner(db, k, item_id, emp_id):
    """Single audited action (POST /api/cps/<id>/primary_owner): one primary per item (E20)."""
    if not _open_asg(db, k, item_id, emp_id):
        raise ApiError('not_found', 'That employee is not a current owner of this item', status=404)
    before = _primary_owner(db, k, item_id)
    _set_primary_owner(db, k, item_id, emp_id)
    return before


def _set_primary_link(db, table, col, emp_id, target, on):
    if on:
        db.execute(f'UPDATE main.{table} SET is_primary=0 WHERE emp_id=?', (emp_id,))
    db.execute(f'UPDATE main.{table} SET is_primary=? WHERE emp_id=? AND {col}=?', (1 if on else 0, emp_id, target))


def apply(db, kind, entries):
    """Legacy-table changes first, then reconcile(), then Valid_From and Primary on the
    resulting open assignments. Returns (row_no, key, outcome, before, after) for undo."""
    out = []
    if kind == 'emp_links':
        for e in entries:
            if e['outcome'] not in ('new', 'updated'):
                continue
            op = e['op']
            t, c = op['table'], op['col']
            prim = 'is_primary' if t != 'emp_roles' else None
            cur = db.execute(f'SELECT * FROM main.{t} WHERE emp_id=? AND {c}=?', (op['emp_id'], op['target'])).fetchone()
            before = {'present': bool(cur), 'primary': bool(cur[prim]) if (cur and prim) else None,
                      'primary_was': [r[0] for r in db.execute(f'SELECT {c} FROM main.{t} WHERE emp_id=? AND is_primary=1',
                                                               (op['emp_id'],))] if prim else []}
            if op.get('remove'):
                db.execute(f'DELETE FROM main.{t} WHERE emp_id=? AND {c}=?', (op['emp_id'], op['target']))
            else:
                if not cur:
                    cols = f'emp_id, {c}' + (', is_primary' if prim else '')
                    vals = (op['emp_id'], op['target']) + ((0,) if prim else ())
                    db.execute(f'INSERT INTO main.{t}({cols}) VALUES({",".join("?" * len(vals))})', vals)
                if prim and op.get('primary') is not None:
                    _set_primary_link(db, t, c, op['emp_id'], op['target'], op['primary'])
            out.append((e['row_no'], e['key'], e['outcome'], before, dict(op, present=not op.get('remove'))))
        return out
    pending = []
    for e in entries:
        if e['outcome'] not in ('new', 'updated'):
            continue
        op = e['op']
        k = op['k']
        a = _open_asg(db, k, op['item_id'], op['emp_id'])
        before = {'present': _is_owner(db, k, op['item_id'], op['emp_id']),
                  'valid_from': a['valid_from'] if a else None, 'primary_was': _primary_owner(db, k, op['item_id'])}
        if op.get('remove'):
            db.execute(f'DELETE FROM main.{k}_owners WHERE {k}_id=? AND emp_id=?', (op['item_id'], op['emp_id']))
            db.execute(f'DELETE FROM main.emp_{k}s WHERE {k}_id=? AND emp_id=?', (op['item_id'], op['emp_id']))
        elif e['outcome'] == 'new':
            db.execute(f'INSERT OR IGNORE INTO main.{k}_owners({k}_id, emp_id) VALUES(?,?)', (op['item_id'], op['emp_id']))
        pending.append((e, op, before))
    asg.reconcile(db)
    for e, op, before in pending:
        k = op['k']
        a = _open_asg(db, k, op['item_id'], op['emp_id'])
        if a and op.get('valid_from'):
            db.execute(f'UPDATE main.{k}_assignments SET valid_from=? WHERE id=?', (op['valid_from'], a['id']))
        if a and op.get('primary') is not None:
            _set_primary_owner(db, k, op['item_id'], op['emp_id'] if op['primary'] else None
                               if before['primary_was'] == op['emp_id'] else before['primary_was'])
        a = _open_asg(db, k, op['item_id'], op['emp_id'])
        after = dict(op, present=not op.get('remove'), valid_from=a['valid_from'] if a else None,
                     asg_id=a['id'] if a else None)
        out.append((e['row_no'], e['key'], e['outcome'], before, after))
    return out


def undo(db, kind, rows):
    """Reverse in the legacy tables (reconcile then closes or opens assignments as new rows);
    a back-dated start or a primary flag is restored on the assignment this batch changed."""
    recs = [(json.loads(r['before_json'] or 'null') or {}, json.loads(r['after_json'] or '{}'), r['record_key'])
            for r in rows]
    if kind == 'emp_links':
        for before, after, key in recs:
            t, c = after['table'], after['col']
            cur = db.execute(f'SELECT 1 FROM main.{t} WHERE emp_id=? AND {c}=?', (after['emp_id'], after['target'])).fetchone()
            if bool(cur) != after['present']:
                raise ApiError('batch_undo_blocked', f'{key} changed after this batch; undo is refused', status=409)
        for before, after, key in recs:
            t, c = after['table'], after['col']
            if before['present'] and not after['present']:
                db.execute(f'INSERT INTO main.{t}(emp_id, {c}) VALUES(?,?)', (after['emp_id'], after['target']))
            elif not before['present'] and after['present']:
                db.execute(f'DELETE FROM main.{t} WHERE emp_id=? AND {c}=?', (after['emp_id'], after['target']))
            if t != 'emp_roles' and before['present']:   # the row exists again: restore its primary flag
                db.execute(f'UPDATE main.{t} SET is_primary=0 WHERE emp_id=?', (after['emp_id'],))
                for target in before.get('primary_was') or []:
                    db.execute(f'UPDATE main.{t} SET is_primary=1 WHERE emp_id=? AND {c}=?', (after['emp_id'], target))
        return
    for before, after, key in recs:
        k = after['k']
        if _is_owner(db, k, after['item_id'], after['emp_id']) != after['present']:
            raise ApiError('batch_undo_blocked', f'{key} changed after this batch; undo is refused', status=409)
        a = _open_asg(db, k, after['item_id'], after['emp_id'])
        if after['present'] and (not a or a['valid_from'] != after['valid_from']):
            raise ApiError('batch_undo_blocked', f'The ownership {key} changed after this batch; undo is refused',
                           status=409)
    for before, after, key in recs:
        k = after['k']
        if after['present'] and before['present'] and before.get('valid_from') and after.get('asg_id'):
            db.execute(f'UPDATE main.{k}_assignments SET valid_from=? WHERE id=?', (before['valid_from'], after['asg_id']))
        if after['present'] and not before['present']:
            db.execute(f'DELETE FROM main.{k}_owners WHERE {k}_id=? AND emp_id=?', (after['item_id'], after['emp_id']))
            db.execute(f'DELETE FROM main.emp_{k}s WHERE {k}_id=? AND emp_id=?', (after['item_id'], after['emp_id']))
            if after.get('asg_id'):   # the assignment this batch created: no false history is left behind
                db.execute(f'DELETE FROM main.{k}_assignments WHERE id=?', (after['asg_id'],))
        elif not after['present'] and before['present']:
            db.execute(f'INSERT OR IGNORE INTO main.{k}_owners({k}_id, emp_id) VALUES(?,?)', (after['item_id'], after['emp_id']))
    asg.reconcile(db)
    for before, after, key in recs:
        if 'primary' in after or after.get('primary') is not None:
            _set_primary_owner(db, after['k'], after['item_id'], before.get('primary_was'))
