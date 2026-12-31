"""The audit log as something read, not only written.

Deferred in TODOS.md from Phase 1 "to Phase 3, alongside the approval workflow",
and this is that point. Under OD-W3 (b) an approval moves no figure, so the
record that a named person looked at a failure *is* the deliverable — a trail
nobody can read is not one.
"""
import datetime
import io

from conftest import login

FAIL = {'date': '2026-11-10', 'emp_code': 'A-002', 'cp_ref': 'A-CP-1',
        'total': 10, 'compliant': 4, 'actual_val': 60.0}      # under the 90.25 bar: NC


def _rejected_result(head):
    pid = head.post('/api/perf/quick', json=FAIL).get_json()['id']
    head.post(f'/api/workflow/{pid}/take')
    head.post(f'/api/workflow/{pid}/reject', json={'reason': 'the memo says 70'})
    return pid


def test_reading_the_trail_needs_audit_view(env):
    r = login('heada').get('/api/audit_log')
    assert r.status_code == 403 and r.get_json()['code'] == 'forbidden_capability'


def test_the_lifecycle_of_one_result_can_be_read_back(env):
    """What 3b writes is what this has to be able to show."""
    pid = _rejected_result(login('heada'))
    adm = login('admin_demo', dept='demo_a')
    log = adm.get('/api/audit_log?action=WF_').get_json()
    assert [r['action'] for r in log['rows']] == ['WF_REJECT', 'WF_TAKE'], 'newest first'
    assert {r['target_id'] for r in log['rows']} == {pid}
    assert log['rows'][0]['reason'] == 'the memo says 70'
    assert 'submitted' in log['rows'][1]['old_value'] and 'under_review' in log['rows'][1]['new_value']
    # and the whole story of that one result, lifecycle and write together
    whole = adm.get(f'/api/audit_log?target_id={pid}').get_json()
    assert {r['action'] for r in whole['rows']} >= {'PERF_ADD', 'WF_TAKE', 'WF_REJECT'}


def test_free_text_and_the_other_filters_narrow_the_same_trail(env):
    pid = _rejected_result(login('heada'))
    adm = login('admin_demo', dept='demo_a')
    assert [r['action'] for r in adm.get('/api/audit_log?q=memo says').get_json()['rows']] \
        == ['WF_REJECT'], 'free text reaches the reason'
    assert adm.get('/api/audit_log?dept=demo_b').get_json()['rows'] == []
    assert {r['target_id'] for r in adm.get('/api/audit_log?entity=perf').get_json()['rows']} == {pid}
    assert adm.get('/api/audit_log?actor=Nobody At All').get_json()['rows'] == []
    assert 'WF_TAKE' in adm.get('/api/audit_log').get_json()['actions'], \
        'the screen offers the actions that exist, not a list it carries'


def test_an_attachment_is_in_the_trail_with_what_it_was(env):
    head = login('heada')
    pid = head.post('/api/perf/quick', json=FAIL).get_json()['id']
    head.c.post(f'/api/perf/{pid}/evidence',
                data={'file': (io.BytesIO(b'%PDF-1.4 memo'), 'memo.pdf')},
                headers={'X-CSRF-Token': head.csrf, 'X-Requested-With': 'XMLHttpRequest'},
                content_type='multipart/form-data')
    adm = login('admin_demo', dept='demo_a')
    row = adm.get('/api/audit_log?action=EVIDENCE_').get_json()['rows'][0]
    assert row['action'] == 'EVIDENCE_ADD' and 'memo.pdf' in row['detail']
    assert 'sha256' in row['new_value'], 'what was attached, not just that something was'


def test_paging_is_by_id_so_a_row_arriving_mid_read_cannot_repeat_one(env):
    head = login('heada')
    _rejected_result(head)
    adm = login('admin_demo', dept='demo_a')
    first = adm.get('/api/audit_log?limit=2').get_json()
    assert len(first['rows']) == 2 and first['next_before_id']
    head.post('/api/perf/quick', json=dict(FAIL, bs_month='Bhadra', date=None, fy='2083-84'))
    second = adm.get(f"/api/audit_log?limit=2&before_id={first['next_before_id']}").get_json()
    ids = [r['id'] for r in first['rows'] + second['rows']]
    assert len(set(ids)) == len(ids), 'an offset would have shown one of these twice'
    assert ids == sorted(ids, reverse=True)


def test_a_date_range_covers_the_whole_of_its_last_day(env):
    login('heada').post('/api/perf/quick', json=FAIL)
    adm = login('admin_demo', dept='demo_a')
    today = datetime.datetime.now(datetime.timezone.utc).date()
    assert adm.get(f'/api/audit_log?from={today}&to={today}').get_json()['rows'], \
        'a row written late in the day is still in that day'
    gone = today - datetime.timedelta(days=1)
    assert adm.get(f'/api/audit_log?to={gone}').get_json()['rows'] == []
