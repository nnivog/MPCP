"""The scheduled daily backup (TODOS: Infrastructure, deferred from Phase 0).

Phase 0 delivered manual, pre-migration and pre-delete backups. Everything since
has made the gap worse: Phase 2 rewrites every stored score, and Phase 3 put
evidence files inside the backup. A pilot with real data needs a backup nobody
has to remember to take.

The decision is kept out of the thread so it can be tested as what it is: a
question about a date, not about timing.
"""
import datetime
import os

import pytest

from conftest import A
from database import backup

AT = '02:00'
NOW = datetime.datetime(2026, 12, 31, 3, 0)


def _daily(date, kind=backup.DAILY):
    return {'kind': kind, 'created_at': f'{date}T02:00:05'}


def test_a_day_without_one_is_due_and_a_day_with_one_is_not(env):
    assert backup.daily_due(NOW, [], AT), 'nothing yet today'
    assert not backup.daily_due(NOW, [_daily('2026-12-31')], AT)
    assert backup.daily_due(NOW, [_daily('2026-12-30')], AT), 'yesterday is not today'


def test_nothing_is_due_before_the_hour_or_when_it_is_turned_off(env):
    assert not backup.daily_due(datetime.datetime(2026, 12, 31, 1, 59), [], AT)
    assert backup.daily_due(datetime.datetime(2026, 12, 31, 2, 0), [], AT), 'on the minute'
    assert not backup.daily_due(NOW, [], ''), 'an empty time turns it off'


def test_only_a_scheduled_backup_counts_as_the_scheduled_one(env):
    """A manual backup someone took at nine is not the night's backup, and a
    pre-migration one is a different promise."""
    for kind in ('manual', 'pre-migration', 'pre-rescore'):
        assert backup.daily_due(NOW, [_daily('2026-12-31', kind)], AT), kind


def test_a_restart_catches_up_rather_than_skipping_the_day(env):
    """Keyed on the date, not on an interval since the last run: an app that was
    off at 02:00 takes the day's backup when it comes back, and only one."""
    assert backup.daily_due(datetime.datetime(2026, 12, 31, 23, 50), [_daily('2026-12-30')], AT)


def test_run_daily_takes_exactly_one_backup_a_day_and_it_rotates(env):
    first = backup.run_daily(A.CFG, NOW)
    assert first and first['kind'] == backup.DAILY and first['pinned'] is False, \
        '30 nights of history is the point; a pinned daily would never be let go'
    assert backup.run_daily(A.CFG, NOW) is None, 'called again the same day: nothing'
    tomorrow = NOW + datetime.timedelta(days=1)
    assert backup.run_daily(A.CFG, tomorrow)['id'] != first['id']
    kinds = [b['kind'] for b in backup.list_backups(A.CFG)]
    assert kinds.count(backup.DAILY) == 2


def test_the_backup_it_takes_is_a_real_one_evidence_and_all(env):
    os.makedirs(os.path.join(A.CFG.EVIDENCE_DIR, 'demo_a', 'p1'), exist_ok=True)
    with open(os.path.join(A.CFG.EVIDENCE_DIR, 'demo_a', 'p1', 'memo.pdf'), 'wb') as f:
        f.write(b'%PDF-1.4 memo')
    m = backup.run_daily(A.CFG, NOW)
    assert m['evidence']['files'] == 1
    assert backup.verify_dir(os.path.join(A.CFG.BACKUP_DIR, m['id'])) == []


def test_a_time_that_is_not_a_time_stops_the_app_rather_than_guessing(env):
    """A typo would otherwise become a silent 02:00, and the first anyone would
    know is that backups happen at the wrong time."""
    import config
    old = os.environ.get('MPCP_BACKUP_DAILY_AT')
    try:
        os.environ['MPCP_BACKUP_DAILY_AT'] = 'two in the morning'
        with pytest.raises(config.ConfigError) as e:
            config.load()
        assert e.value.code == 'config_bad_backup_time' and 'HH:MM' in e.value.fix
        os.environ['MPCP_BACKUP_DAILY_AT'] = ''
        assert config.load().BACKUP_DAILY_AT == '', 'empty is off, not invalid'
    finally:
        os.environ.pop('MPCP_BACKUP_DAILY_AT', None)
        if old is not None:
            os.environ['MPCP_BACKUP_DAILY_AT'] = old


def test_a_backup_is_stamped_with_the_instant_it_was_judged_due(env):
    """`create_backup` read the clock twice on its own while the caller that
    decided it was due had read it once already — three reads for one backup.

    Most days they agree. Across midnight they do not: a backup begun at
    23:59:59 was filed under tomorrow, and the next day `daily_due` saw tomorrow
    already done and took none. A date-keyed schedule exists precisely so that a
    day cannot be skipped, so this is the schedule failing at its own promise.
    It also made the suite's result depend on the date it was run.
    """
    eve = datetime.datetime(2026, 12, 31, 23, 59, 59)
    m = backup.run_daily(A.CFG, eve)
    assert m, 'after 02:00 with nothing taken today, one is due'
    assert m['created_at'].startswith('2026-12-31'), m['created_at']
    assert m['id'].startswith('20261231-235959'), m['id']

    # the same evening: already taken
    assert backup.run_daily(A.CFG, eve) is None

    # and the new year is a new day, which the old code would have skipped
    nextday = datetime.datetime(2027, 1, 1, 2, 30)
    m2 = backup.run_daily(A.CFG, nextday)
    assert m2 and m2['created_at'].startswith('2027-01-01'), 'a new day is owed its own backup'
