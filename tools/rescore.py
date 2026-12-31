"""Recompute every stored performance figure through the scoring service.

  python tools/rescore.py --review    [--data-dir DIR] [--json]
  python tools/rescore.py --dry-run   [--data-dir DIR] [--json]
  python tools/rescore.py --apply --yes [--data-dir DIR] [--json]

MPCP_SCORING_POLICY.md §4 item 3: existing rows are recomputed on a dry run first,
with the before/after difference reported to the owner **before** anything is
written. No score silently changes.

  --review   what still needs an owner's decision: every CP whose tolerance,
             direction or target is unset, or whose direction the m0008 migration
             only guessed (OD-S6). Exit 3 while a **live** CP has no tolerance,
             which is the gate item; a guessed direction is reported and does not
             block, because only a person can confirm it.
  --dry-run  what --apply would change, row by row and in summary. Writes nothing.
  --apply    writes it, after a backup, one transaction per database. Refused
             while any live CP has no tolerance, because rescoring then would
             replace real C/NC verdicts with PENDING_POLICY wholesale before the
             owner has set the rules it is waiting for (policy 3.2).
"""
import collections
import os

import _cli

p = _cli.parser(__doc__)
grp = p.add_mutually_exclusive_group(required=True)
grp.add_argument('--review', action='store_true', help="CPs awaiting an owner's decision (OD-S6)")
grp.add_argument('--dry-run', action='store_true', help='report the change, write nothing')
grp.add_argument('--apply', action='store_true', help='write it, after a backup')
p.add_argument('--yes', action='store_true', help='confirm --apply')
p.add_argument('--limit', type=int, default=20, help='sample rows to print per department (default 20)')
a = p.parse_args()
cfg = _cli.load_config(a)

from database import backup as backups, core, runner          # noqa: E402
from services import scoring_service as sc                    # noqa: E402

#: the issues m0008 records that live state cannot show on its own. `tolerance_unset`
#: is deliberately absent: whether a tolerance is set is a fact about `cps`, and the gate
#: item is about the live table (policy 3.2) — "no CP in any live department database has
#: an unset tolerance". Reading it from the migration log as well kept a CP flagged after
#: the owner had set it, which left --review permanently dirty and --apply refusing for
#: ever, so the Phase 2 gate could not be closed at all. /api/auth/me's banner reads `cps`
#: alone; this now agrees with it.
_SEEDED = ('direction_seeded', 'target_unparsed', 'unit_missing')


def dept_dbs():
    return [x for x in runner.all_db_paths(cfg.DATA_DIR)
            if runner.target_of(x) == 'department' and os.path.exists(x)]


def cp_review(db):
    """Every CP whose scoring rule is unset or was only guessed, with what the
    migration said about it.

    Whether the rule is *set* is read from `cps` alone, so a CP the owner has
    completed stops blocking the gate. A direction the migration only guessed
    leaves no trace in `cps`, so that note stays until a person confirms it
    (policy 3.1: "keeps producing figures but is flagged") — it is reported, and
    `review()` says what it means, but it never blocks.
    """
    issues, said = collections.defaultdict(list), collections.defaultdict(list)
    for r in db.execute("SELECT row_id, issue, detail FROM migration_report "
                        "WHERE table_name='cps' AND issue IN (%s)" % ','.join('?' * len(_SEEDED)), _SEEDED):
        issues[r['row_id']].append(r['issue'])
        if r['detail']:
            said[r['row_id']].append(r['detail'])
    out = []
    for c in db.execute('SELECT id, ref, title, direction, target_val, min_val, max_val, unit, '
                        'tolerance_pct, weight, deleted_at FROM cps ORDER BY ref'):
        needs = []
        if c['tolerance_pct'] is None:
            needs.append('tolerance_unset')
        if not c['direction']:
            needs.append('direction_unset')
        elif c['direction'] == 'range':
            if c['min_val'] is None or c['max_val'] is None:
                needs.append('bounds_unset')
        elif c['target_val'] is None:
            needs.append('target_unset')
        if not c['unit']:
            needs.append('unit_unset')
        # a direction the migration only guessed still wants a human to confirm it
        needs += [i for i in issues.get(c['id'], []) if i not in needs]
        if needs:
            out.append({'cp_id': c['id'], 'ref': c['ref'], 'title': c['title'],
                        'deleted': bool(c['deleted_at']), 'needs': sorted(set(needs)),
                        'migration_said': said.get(c['id'], []),
                        'direction': c['direction'], 'target_val': c['target_val'],
                        'unit': c['unit'], 'tolerance_pct': c['tolerance_pct'], 'weight': c['weight']})
    return out


def recompute(db):
    """(changes, reasons) for one department. Reads only."""
    rows = db.execute(
        'SELECT p.id, p.emp_code, p.cp_ref, p.period_key, p.actual_val, p.status, '
        '       p.achievement_pct, p.score_pct, p.status_override, '
        '       c.direction, c.target_val, c.min_val, c.max_val, c.tolerance_pct, c.weight '
        'FROM perf p LEFT JOIN cps c ON c.id = p.cp_id '
        'ORDER BY p.period_key, p.emp_code, p.cp_ref').fetchall()
    changes, reasons, kept = [], collections.Counter(), 0
    for r in rows:
        try:
            s = sc.score_row(r['actual_val'], {k: r[k] for k in sc.CP_FIELDS})
        except sc.PolicyError as e:
            reasons[f'policy_error: {e}'] += 1
            continue
        if s['reason']:
            reasons[s['reason']] += 1
        # OD-S8: a person chose this status. The figures beside it are still
        # recomputed — they are a measurement — but the verdict is theirs to keep.
        verdict = r['status_override'] or s['status']
        if r['status_override']:
            kept += 1
        same = (verdict == r['status']
                and s['achievement_pct'] == r['achievement_pct']
                and s['score_pct'] == r['score_pct'])
        if same:
            continue
        changes.append({
            'id': r['id'], 'emp_code': r['emp_code'], 'cp_ref': r['cp_ref'],
            'period_key': r['period_key'], 'actual_val': r['actual_val'],
            'from': {'status': r['status'], 'achievement_pct': r['achievement_pct'],
                     'score_pct': r['score_pct']},
            'to': {'status': verdict, 'achievement_pct': s['achievement_pct'],
                   'score_pct': s['score_pct']},
            'overridden': bool(r['status_override']),
            'reason': s['reason']})
    return len(rows), changes, reasons, kept


def kind_of(ch):
    was, now = ch['from']['status'], ch['to']['status']
    if was == now:
        return 'figure only'
    if now == sc.PENDING_POLICY:
        return f'{was} -> not scored'
    if was == sc.PENDING_POLICY or was is None:
        return f'not scored -> {now}'
    return f'{was} -> {now}'


def review():
    report, blocking = {}, 0
    for path in dept_dbs():
        db = core.connect(path)
        try:
            items = cp_review(db)
        except Exception as e:
            _cli.fail(a, 'db_not_ready', f'{os.path.basename(path)}: {e}',
                      'run python tools/migrate.py --apply first')
        finally:
            db.close()
        report[os.path.basename(path)] = items
        blocking += sum(1 for i in items if not i['deleted'] and 'tolerance_unset' in i['needs'])
    lines = []
    for name, items in report.items():
        if not items:
            lines.append(f'{name}: every CP has a complete scoring rule')
            continue
        lines.append(f'{name}: {len(items)} CP(s) need a decision')
        for i in items:
            vals = (f"direction={i['direction'] or '-'} target={i['target_val'] if i['target_val'] is not None else '-'}"
                    f" unit={i['unit'] or '-'} tolerance={i['tolerance_pct'] if i['tolerance_pct'] is not None else '-'}"
                    f" weight={i['weight'] if i['weight'] is not None else 'equal share'}")
            lines.append(f"   {i['ref']}{' [deleted]' if i['deleted'] else ''}: {', '.join(i['needs'])}")
            lines.append(f"      {vals}  {(i['title'] or '')[:60]}")
            for d in i['migration_said']:
                lines.append(f'      migration: {d}')
    lines.append('')
    if blocking:
        lines.append(f'{blocking} live CP(s) have no tolerance. The Phase 2 gate needs that at zero.')
        lines.append('Set them in Master Setup -> CPs, then re-run --review.')
    else:
        lines.append('No live CP is missing a tolerance: that Phase 2 gate item is met.')
        if any(items for items in report.values()):
            lines.append('The CPs above are scoreable; what they still want is an owner confirming '
                         'the direction the migration guessed (OD-S6).')
    _cli.out(a, {'ok': blocking == 0, 'blocking': blocking, 'departments': report}, '\n'.join(lines))
    if blocking:
        raise SystemExit(_cli.NEEDS_REVIEW)


def summarise():
    """{db name: (row count, changes, reasons)} across every department."""
    data = {}
    for path in dept_dbs():
        db = core.connect(path)
        try:
            data[os.path.basename(path)] = recompute(db)
        except Exception as e:
            _cli.fail(a, 'db_not_ready', f'{os.path.basename(path)}: {e}',
                      'run python tools/migrate.py --apply first')
        finally:
            db.close()
    return data


def overrides_at_risk(changes):
    """Rows whose stored verdict a rescore would replace, and cannot vouch for.

    Since m0009 a status a person set is recorded in `perf.status_override`, and
    those rows keep their verdict. A row written **before** that migration has no
    marker, so a stored C/NC/NA disagreeing with the computed verdict is *either*
    a stale pre-policy status *or* a correction whose record was never kept — and
    this cannot tell them apart. Those are the rows listed here (OD-S8).
    """
    return [c for c in changes
            if c['from']['status'] in ('C', 'NC', 'NA')
            and c['to']['status'] != c['from']['status']
            and not c['overridden']]


def report_lines(data):
    lines, total = [], 0
    for name, (rows, changes, reasons, kept) in data.items():
        total += len(changes)
        lines.append(f'{name}: {rows} result(s), {len(changes)} would change'
                     + (f', {kept} keep a status a person set' if kept else ''))
        for kind, n in sorted(collections.Counter(kind_of(c) for c in changes).items()):
            lines.append(f'   {n:>6}  {kind}')
        if reasons:
            lines.append('   not scored, by reason: '
                         + ', '.join(f'{k} x{v}' for k, v in sorted(reasons.items())))
        by_cp = collections.Counter(c['cp_ref'] for c in changes)
        if by_cp:
            lines.append('   by CP: ' + ', '.join(f'{k} x{v}' for k, v in by_cp.most_common(10)))
        risky = overrides_at_risk(changes)
        if risky:
            lines.append(f'   !! {len(risky)} row(s) carry a stored C/NC/NA that the rescore would '
                         f'replace and cannot vouch for: they predate m0009, so a')
            lines.append('      correction whose record was never kept looks exactly like a stale '
                         'pre-policy status (OD-S8). Read these before applying:')
            for c in risky[:a.limit]:
                lines.append(f"      {c['period_key']} {c['emp_code']} {c['cp_ref']}: "
                             f"{c['from']['status']} -> {c['to']['status']}")
            if len(risky) > a.limit:
                lines.append(f'      ... and {len(risky) - a.limit} more')
        for c in changes[:a.limit]:
            f, t = c['from'], c['to']
            lines.append(f"   {c['period_key']} {c['emp_code']:>8} {c['cp_ref']:>10} "
                         f"actual={c['actual_val']}  "
                         f"{f['status']}/{f['score_pct']} -> {t['status']}/{t['score_pct']}"
                         + (f"  ({c['reason']})" if c['reason'] else ''))
        if len(changes) > a.limit:
            lines.append(f'   ... and {len(changes) - a.limit} more (use --json for all)')
    return lines, total


if a.review:
    review()
    raise SystemExit(0)

data = summarise()
lines, total = report_lines(data)

if a.dry_run:
    lines.append('')
    lines.append(f'{total} result(s) would change. Nothing was written.')
    if total:
        lines.append('Review this, then: python tools/rescore.py --apply --yes')
    else:
        lines.append('Every stored result already matches the approved rules.')
    _cli.out(a, {'ok': True, 'dry_run': True, 'would_change': total,
                 'overrides_at_risk': sum(len(overrides_at_risk(v[1])) for v in data.values()),
                 'overrides_kept': sum(v[3] for v in data.values()),
                 'departments': {k: {'rows': v[0], 'changes': v[1], 'reasons': dict(v[2]),
                                     'overrides_kept': v[3],
                                     'overrides_at_risk': overrides_at_risk(v[1])}
                                 for k, v in data.items()}}, '\n'.join(lines))
    raise SystemExit(0)

# ── apply ───────────────────────────────────────────────────────────────────
_cli.require_yes(a, f'{total} stored result(s) will be rewritten')
if _cli.app_running(cfg):
    _cli.fail(a, 'app_running', 'the MPCP app is running on this data directory',
              'stop the app, then re-run')

unset = {}
for path in dept_dbs():
    db = core.connect(path)
    try:
        unset[os.path.basename(path)] = [i['ref'] for i in cp_review(db)
                                         if not i['deleted'] and 'tolerance_unset' in i['needs']]
    finally:
        db.close()
if any(unset.values()):
    _cli.fail(a, 'tolerance_unset',
              'some live CPs still have no tolerance, so rescoring would replace real C/NC '
              'verdicts with "not scored" before the rules they are waiting for exist',
              'set every tolerance (tools/rescore.py --review lists them), then re-run',
              {k: ', '.join(v) for k, v in unset.items() if v})

backup = backups.create_backup(cfg, kind='pre-rescore', note=f'{total} result(s) rescored')
written = {}
for path in dept_dbs():
    name = os.path.basename(path)
    changes = data[name][1]
    if not changes:
        written[name] = 0
        continue
    db = core.connect(path)
    try:
        with core.immediate(db):
            for c in changes:
                db.execute('UPDATE perf SET status=?, achievement_pct=?, score_pct=? WHERE id=?',
                           (c['to']['status'], c['to']['achievement_pct'], c['to']['score_pct'], c['id']))
        written[name] = len(changes)
    finally:
        db.close()
_cli.out(a, {'ok': True, 'written': written, 'backup': backup['id']},
         '\n'.join(lines + ['', f"rescored: {sum(written.values())} result(s)",
                            f"backup before the write: {backup['id']}"]))
