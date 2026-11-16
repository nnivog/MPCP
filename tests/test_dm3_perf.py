"""T36: a 200,000-row dataset file previews and commits within the budget, and a
dashboard read during the commit is not blocked (C.10 E1). Slow: runs only with
MPCP_PERF_TESTS=1 (python -m pytest tests/test_dm3_perf.py)."""
import io
import os
import threading
import time

import pytest

from conftest import dept_db, login

ROWS = int(os.environ.get('MPCP_PERF_ROWS', '200000'))
pytestmark = pytest.mark.skipif(os.environ.get('MPCP_PERF_TESTS') != '1', reason='set MPCP_PERF_TESTS=1')


def test_200k_rows_within_budget(env):
    db = dept_db('demo_a')
    db.execute("INSERT INTO locations(id,code,name,type) VALUES('L1','BIR','Birgunj','Office')")
    db.execute("INSERT INTO sectors(id,code,name) VALUES('S1','WhBAT','Warehouse Battery')")
    db.commit()
    h = login('heada')
    assert h.post('/api/datasets', json={'code': 'BIG', 'name': 'Big', 'companies': ['STPL'],
                                         'cps': ['A-CP-1']}).status_code == 200
    lines = ['Company,Doc_No,Doc_Line,CP_Ref,Emp_Code,Event_Date,Branch_Code,Sector_Code,Status,Raw_Status,'
             'Window_From,Window_To']
    for i in range(ROWS):
        lines.append(f'STPL,G{i // 4},{i % 4},A-CP-1,A-002,2026-04-{1 + i % 28:02d},BIR,WhBAT,'
                     f'{"C" if i % 10 else "NC"},x,2026-04-01,2026-04-30')
    data = ('\n'.join(lines) + '\n').encode()
    t0 = time.time()
    p = h.c.post('/api/imports/preview', data={'kind': 'dataset/BIG', 'file': (io.BytesIO(data), 'big.csv')},
                 headers={'X-CSRF-Token': h.csrf}, content_type='multipart/form-data')
    t_preview = time.time() - t0
    assert p.status_code == 200, p.get_json()
    bid = p.get_json()['id']
    reads = []

    def reader():
        time.sleep(1.0)
        c = login('heada')
        t = time.time()
        r = c.get('/api/analytics/by_location')
        reads.append((r.status_code, time.time() - t))

    th = threading.Thread(target=reader)
    th.start()
    t1 = time.time()
    c = h.post(f'/api/imports/{bid}/commit', json={})
    t_commit = time.time() - t1
    th.join()
    assert c.status_code == 200, c.get_json()
    assert c.get_json()['counts']['new'] == ROWS
    print(f'\nT36 rows={ROWS} preview={t_preview:.1f}s commit={t_commit:.1f}s read_during_commit={reads}')
    assert t_preview + t_commit <= 60, (t_preview, t_commit)
    assert reads and reads[0][0] == 200 and reads[0][1] < 1.0, reads
