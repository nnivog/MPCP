"""Numbered migrations. Each module defines:

    ID      int, unique across master and department migrations
    NAME    short description
    master(conn, ctx)        optional, runs on master.db
    department(conn, ctx)    optional, runs on every department DB
    precheck_department(conn) optional, returns a list of problem dicts; a
                             non-empty list aborts that DB's migration

Rules (plan 0.5c): statements run one by one inside the runner's explicit
BEGIN IMMEDIATE transaction; never executescript(); never PRAGMA or ATTACH
inside a migration; INSERTs always name their columns.
"""
import importlib
import os
import re

_HERE = os.path.dirname(os.path.abspath(__file__))


def load_all():
    mods = []
    for fn in sorted(os.listdir(_HERE)):
        m = re.match(r'^m(\d{4})_[a-z0-9_]+\.py$', fn)
        if m:
            mod = importlib.import_module(f'database.migrations.{fn[:-3]}')
            assert mod.ID == int(m.group(1)), fn
            mods.append(mod)
    ids = [m.ID for m in mods]
    assert len(ids) == len(set(ids)), 'duplicate migration id'
    return mods


def add_columns(conn, table, cols):
    """Add only the columns missing in this DB (idempotent)."""
    have = {r[1] for r in conn.execute(f'PRAGMA table_info("{table}")')}
    for name, ddl in cols:
        if name not in have:
            conn.execute(f'ALTER TABLE "{table}" ADD COLUMN {name} {ddl}')


def has_table(conn, table):
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                        (table,)).fetchone() is not None


def run_all(conn, statements):
    for sql in statements:
        conn.execute(sql)
