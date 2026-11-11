"""Test fixtures: a throwaway DATA_DIR built by the migration runner and seeded
with synthetic data (database/demo.py). No live data is ever used."""
import glob
import os
import shutil
import sys
import tempfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
DATA = tempfile.mkdtemp(prefix='mpcp-test-')
os.environ['MPCP_DATA_DIR'] = DATA
os.environ['MPCP_LOGIN_DELAY_S'] = '0'
os.environ.pop('MPCP_SECRET_KEY', None)
os.environ.pop('SECRET_KEY', None)
os.environ.pop('MPCP_ADMIN_INITIAL_PASSWORD', None)

import app as A  # noqa: E402  (bootstraps against the empty DATA dir)
from database import demo, runner, core  # noqa: E402

PASSWORDS = {u[1]: u[2] for u in demo.USERS}


def wipe():
    import gc
    gc.collect()  # close connections a test left unreferenced (Windows keeps files locked)
    for p in glob.glob(os.path.join(DATA, '*')):
        if os.path.isdir(p):
            shutil.rmtree(p, ignore_errors=True)
        else:
            os.remove(p)
    A.CFG.ensure_dirs()


@pytest.fixture
def env():
    """Fresh demo data for every test."""
    wipe()
    demo.seed(A.CFG, runner.migrate_all)
    A._post_migration_fixups()
    yield A
    wipe()


class Client:
    def __init__(self, c):
        self.c = c
        self.csrf = ''

    def _h(self, headers=None, key=None):
        h = {'X-CSRF-Token': self.csrf, 'X-Requested-With': 'XMLHttpRequest'}
        if key:
            h['Idempotency-Key'] = key
        h.update(headers or {})
        return h

    def get(self, url, **kw):
        return self.c.get(url, **kw)

    def post(self, url, json=None, key=None, **kw):
        return self.c.post(url, json=json, headers=self._h(kw.pop('headers', None), key), **kw)

    def put(self, url, json=None, **kw):
        return self.c.put(url, json=json, headers=self._h(), **kw)

    def delete(self, url, json=None, **kw):
        return self.c.delete(url, json=json, headers=self._h(), **kw)


def login(username, password=None, dept=None):
    c = Client(A.app.test_client())
    r = c.c.post('/login', data={'username': username, 'password': password or PASSWORDS[username]})
    assert r.status_code == 302, (username, r.status_code)
    with c.c.session_transaction() as s:
        c.csrf = s['csrf']
    if dept:
        assert c.post('/api/auth/switch_dept', json={'dept_code': dept}).status_code == 200
    return c


@pytest.fixture
def admin(env):
    return login('admin_demo', dept='demo_a')


@pytest.fixture
def heada(env):
    return login('heada')


@pytest.fixture
def staffa(env):
    return login('staffa')


def dept_db(code):
    return core.connect(os.path.join(DATA, f'{code}.db'))


def master_db():
    return core.connect(os.path.join(DATA, 'master.db'))
