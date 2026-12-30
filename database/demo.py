"""Synthetic demo / test data (no live personal data). Used by tools/seed_demo.py
and by the test fixtures, so both always match.

Two departments, demo_a and demo_b, each with employees, MPs, CPs and owners.
Users (passwords are for local demo use only and are flagged must-change=0 so
the quickstart reaches a dashboard; change them before any shared use):
  admin_demo / DemoAdmin-2083   master_admin
  heada / DemoHeadA-2083        dept_admin of demo_a
  staffa / DemoStaffA-2083      staff (user) in demo_a, linked to A-002
  staffb / DemoStaffB-2083      staff (user) in demo_b, linked to B-002
"""
import datetime
import hashlib
import secrets

from database import core

USERS = [
    ('u_admin', 'admin_demo', 'DemoAdmin-2083', 'Demo Master Admin', 'master_admin', None, ''),
    ('u_heada', 'heada', 'DemoHeadA-2083', 'Head A', 'dept_admin', 'demo_a', 'A-001'),
    ('u_headb', 'headb', 'DemoHeadB-2083', 'Head B', 'dept_admin', 'demo_b', 'B-001'),
    ('u_staffa', 'staffa', 'DemoStaffA-2083', 'Staff A', 'user', 'demo_a', 'A-002'),
    ('u_staffa2', 'staffa2', 'DemoStaffA2-2083', 'Staff A2', 'user', 'demo_a', 'A-003'),
    ('u_staffb', 'staffb', 'DemoStaffB-2083', 'Staff B', 'user', 'demo_b', 'B-002'),
    ('u_mod', 'moda', 'DemoModA-2083', 'Moderator A', 'moderator', 'demo_a', ''),
]


def hash_password(pw):
    salt = secrets.token_hex(16)
    return salt + ':' + hashlib.pbkdf2_hmac('sha256', pw.encode(), salt.encode(), 260000).hex()


def seed(cfg, migrate):
    """migrate: callable(cfg) applying migrations (database.runner.migrate_all)."""
    migrate(cfg)
    now = datetime.datetime.now().isoformat(timespec='seconds')
    m = core.connect(cfg.MASTER_DB)
    for code, name in (('demo_a', 'Demo Department A'), ('demo_b', 'Demo Department B')):
        m.execute('INSERT OR IGNORE INTO departments(id,code,name,active,created_at) VALUES(?,?,?,?,?)',
                  ('d_' + code, code, name, 1, now))
    m.commit()
    from database import runner
    for code, p in (('demo_a', 'A'), ('demo_b', 'B')):
        path = cfg.DATA_DIR + f'/{code}.db'
        runner.migrate_new_department(cfg, path)
        d = core.connect(path)
        emps = [(f'{p}1', f'{p}-001', f'Head {p}', 1, None), (f'{p}2', f'{p}-002', f'Staff {p}', 3, f'{p}1'),
                (f'{p}3', f'{p}-003', f'Staff {p}2', 3, f'{p}1')]
        for eid, ecode, name, lvl, mgr in emps:
            d.execute('INSERT INTO employees(id,emp_code,name,role,level,dept,manager_id,email,photo) VALUES(?,?,?,?,?,?,?,?,?)',
                      (eid, ecode, name, 'Demo role', lvl, 'Ops', mgr, '', ''))
        d.execute('INSERT INTO mps(id,ref,title,target,freq,kpi_c,kpi_nc,kpi_total) VALUES(?,?,?,?,?,?,?,?)',
                  (f'mp{p}1', f'{p}-MP-1', f'Demo managing point {p}', '100%', 'Monthly', 0, 0, 0))
        # Structured per MPCP_SCORING_POLICY.md 3.1: a CP created after migration 0008
        # carries its own direction, target and tolerance. The weights total 100 (3.4).
        d.execute('INSERT INTO cps(id,ref,title,target,freq,source,mp_id,metric_type,direction,'
                  'target_val,unit,tolerance_pct,weight) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',
                  (f'cp{p}1', f'{p}-CP-1', f'Demo checking point {p}1', '95%', 'Daily', 'Manual',
                   f'mp{p}1', 'percentage', 'higher_better', 95.0, '%', 5.0, 60.0))
        d.execute('INSERT INTO cps(id,ref,title,target,freq,source,mp_id,metric_type,direction,'
                  'target_val,unit,tolerance_pct,weight) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',
                  (f'cp{p}2', f'{p}-CP-2', f'Demo checking point {p}2 (days)', '3 Days', 'Daily',
                   'System', f'mp{p}1', 'duration', 'lower_better', 3.0, 'Days', 0.0, 40.0))
        for cp, emp in ((f'cp{p}1', f'{p}2'), (f'cp{p}2', f'{p}2'), (f'cp{p}1', f'{p}3')):
            d.execute('INSERT INTO cp_owners(cp_id,emp_id) VALUES(?,?)', (cp, emp))
        d.execute('INSERT INTO mp_owners(mp_id,emp_id) VALUES(?,?)', (f'mp{p}1', f'{p}1'))
        from services import assignment_service
        assignment_service.reconcile(d)
        d.execute("UPDATE cp_assignments SET valid_from='1900-01-01'")
        d.execute("UPDATE mp_assignments SET valid_from='1900-01-01'")
        d.commit()
        d.close()
    for uid_, uname, pw, full, role, dept, ecode in USERS:
        emp_id = None
        if ecode:
            emp_id = ecode.replace('-00', '')  # A-002 -> A2
        m.execute('INSERT OR IGNORE INTO users(id,username,password_hash,full_name,role,dept_code,emp_code,active,'
                  'created_at,must_change_password,employee_id) VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                  (uid_, uname, hash_password(pw), full, role, dept, ecode, 1, now, 0, emp_id))
    m.commit()
    m.close()
