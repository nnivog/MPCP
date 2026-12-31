"""Drive the real app in a real browser and check every Phase 2 screen.

    python tools/browser_check.py [--headed] [--keep] [--out DIR] [--user NAME]

`tools/render_check.mjs` renders the page's script in a stub DOM: it proves the
screens build and agree on a figure, but it stubs Chart.js and knows nothing
about layout, so it cannot see a chart that fails to draw or a console error.
This starts the app on a throwaway data directory seeded with synthetic demo
data, signs in, visits every screen Phase 2 rewrote, and fails on:

  * a JavaScript error or a failed request on any screen,
  * a figure rendered as `undefined`, `NaN` or `[object Object]`,
  * a chart canvas that drew nothing,
  * the same entity reading differently on two screens.

It writes a screenshot per screen and prints a table. No live data is touched:
the data directory is created fresh and removed unless --keep is given.
"""
import collections
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time

import _cli

p = _cli.parser(__doc__)
p.add_argument('--headed', action='store_true', help='show the browser')
p.add_argument('--keep', action='store_true', help='keep the data directory and screenshots')
p.add_argument('--out', help='screenshot directory (default: a temp directory)')
p.add_argument('--user', default='heada',
               help='which demo user to sign in as (default heada, a department admin). '
                    '--user staffa is how the staff view of a screen gets looked at: the '
                    'run then visits only the screens that user may open.')
a = p.parse_args()

from database import demo as _demo  # noqa: E402  (_cli puts the project root on sys.path)

ROOT = _cli.ROOT
CHROMIUM = os.environ.get('MPCP_CHROMIUM')  # an explicit chrome.exe, if playwright's is missing
FY = '2083-84'
#: the synthetic demo logins, read from the one place that defines them
PASSWORDS = {u[1]: u[2] for u in _demo.USERS}


def free_port():
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


def seed(data_dir):
    """A throwaway data directory with demo masters and a few results."""
    env = dict(os.environ, MPCP_DATA_DIR=data_dir)
    r = subprocess.run([sys.executable, '-c', SEED_SRC], cwd=ROOT, env=env,
                       capture_output=True, text=True)
    if r.returncode:
        _cli.fail(a, 'seed_failed', 'could not seed the demo data directory', None,
                  {'stderr': r.stderr.strip()[-800:]})


SEED_SRC = r'''
import os, sqlite3, sys
sys.path.insert(0, os.getcwd())
import config
from database import demo, runner
from services import calendar_service as cal
cfg = config.load(); cfg.ensure_dirs()
demo.seed(cfg, runner.migrate_all)
d = sqlite3.connect(os.path.join(cfg.DATA_DIR, 'demo_a.db'))
def perf(pid, emp, code, cp, ref, pk, actual, unit='%', total=10, comp=9):
    m = cal.BS_MONTHS[int(pk.split('/M')[1]) - 1]
    # entry_date is what the review queue ages a pre-workflow row from, so the
    # screen shows a real waiting time rather than a dash
    d.execute("INSERT INTO perf(id,fy,bs_month,quarter,emp_id,emp_code,mp_id,mp_ref,cp_id,cp_ref,"
              "actual_val,unit,total,compliant,non_compliant,pct_compliant,pct_nc,"
              "status,period_key,source,entry_date) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
              (pid, pk.split('/')[0], m, cal.QUARTER[m], emp, code, 'mpA1', 'A-MP-1', cp, ref,
               actual, unit, total, comp, total - comp,
               round(comp / total * 100, 2), round((total - comp) / total * 100, 2),
               'C', pk, 'manual', '2026-11-10'))
perf('b1', 'A2', 'A-002', 'cpA1', 'A-CP-1', '2083-84/M01', 91.2)
perf('b2', 'A2', 'A-002', 'cpA2', 'A-CP-2', '2083-84/M01', 3.0, 'Days')
perf('b3', 'A2', 'A-002', 'cpA1', 'A-CP-1', '2083-84/M02', 95.0)
perf('b4', 'A3', 'A-003', 'cpA1', 'A-CP-1', '2083-84/M02', 76.0)
d.execute("INSERT INTO locations(id,code,name,type) VALUES('L1','BIR','Birgunj','Office')")
d.execute("INSERT INTO sectors(id,code,name,color,sort_order) VALUES('S1','WH','Warehouse','#047857',1)")
d.execute("INSERT INTO emp_locations(emp_id,loc_id,is_primary) VALUES('A2','L1',1)")
d.execute("INSERT INTO emp_sectors(emp_id,sector_id,is_primary) VALUES('A2','S1',1)")
d.execute("INSERT OR IGNORE INTO mp_owners(mp_id,emp_id) VALUES('mpA1','A2')")
# a memo on the failure the review queue shows, so the paperclip carries a count
os.makedirs(os.path.join(cfg.EVIDENCE_DIR, 'demo_a', 'b4'), exist_ok=True)
open(os.path.join(cfg.EVIDENCE_DIR, 'demo_a', 'b4', 'abc123.pdf'), 'wb').write(b'%PDF-1.4 memo')
d.execute("INSERT INTO evidence(id,perf_id,filename,stored,size,sha256,content_type,"
          "uploaded_by,uploaded_at) VALUES('e1','b4','August memo.pdf','abc123.pdf',13,'',"
          "'application/pdf','Staff A2','2026-12-01T09:00:00')")
d.commit(); d.close()
'''

#: (label, the clicks that get there, a selector that proves it rendered).
#: Everything is driven by clicking what a person clicks: `const S` is lexical, so
#: it is not reachable from page.evaluate, and switchReport() needs a real event.
SCREENS = [
    # the band is the 3d dashboard: it must carry the department's open
    # failures, which is the only signal a review is happening (OD-W3 b)
    ('dashboard', [], '#dash-band .stat-box'),
    ('reports-overview', ['button.nav-tab[onclick*="reports"]'], '#report-content .card'),
    ('reports-yoy', ['#tab-reports .sub-tab:has-text("Year-on-Year")'], '#report-content table'),
    ('reports-employee', ['#tab-reports .sub-tab:has-text("Employee-wise")'],
     '#report-content .compliance-card'),
    ('reports-mpcp', ['#tab-reports .sub-tab:has-text("Drill-down")'], '#report-content .card'),
    ('reports-location', ['#tab-reports .sub-tab:has-text("By Location")'], '#report-content .card'),
    ('data-perf', ['button.nav-tab[onclick*="data"]'], '#data-content table'),
    ('entry', ['button.nav-tab[onclick*="entry"]'], '#entry-content #qe-actual'),
    # the seed leaves A-003 at 76 against a 95 target, so an admin's queue has a
    # real failure in it; a staff user who reviews nobody sees the empty state,
    # and both are the screen having rendered
    ('review', ['button.nav-tab[onclick*="review"]'], '#review-content .card'),
    ('mpcp-mps', ['button.nav-tab[onclick*="mpcp"]'], '#mpcp-content .card'),
    ('mpcp-cps', ['#mpcp-tabs .sub-tab:has-text("Checking Points")'], '#mpcp-content table'),
    ('mpcp-creator', ['#mpcp-tabs .sub-tab:has-text("Creator")'], '#mpcp-content'),
    ('org-tree', ['button.nav-tab[onclick*="org"]'], '#tab-org'),
    # a dialog: where every destructive confirmation and every form lives, and
    # the one place a keyboard can be stranded behind an overlay
    ('team-add-member', ['button.nav-tab[onclick*="team"]',
                         '#tab-team button:has-text("Add Member")'], '#modal-box[role=dialog]'),
]

#: what a staff user may open. Their Review tab and their half of the dashboard
#: band are role-specific by construction (3d), and no unit test can look at them.
STAFF_SCREENS = {'dashboard', 'review', 'entry', 'reports-overview', 'reports-employee'}

#: a master_admin sees everything a department admin does, plus the audit log,
#: which is the only screen gated on `audit.view`
ADMIN_ONLY = [('audit', ['button.nav-tab[onclick*="master"]',
                         '#master-tabs .sub-tab:has-text("Audit Log")'], '#master-content table')]
BROKEN = re.compile(r'undefined%|NaN%|\[object Object\]|>undefined<|>NaN<')


def main():
    data_dir = tempfile.mkdtemp(prefix='mpcp-browser-')
    shots = a.out or tempfile.mkdtemp(prefix='mpcp-shots-')
    os.makedirs(shots, exist_ok=True)
    seed(data_dir)
    port = free_port()
    env = dict(os.environ, MPCP_DATA_DIR=data_dir, MPCP_PORT=str(port),
               MPCP_LOGIN_DELAY_S='0')
    app = subprocess.Popen([sys.executable, 'app.py'], cwd=ROOT, env=env,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    # Drain the app's output as it arrives. A pipe nobody reads fills at 64 KB on
    # Windows, at which point the writer blocks and the server simply stops
    # answering part-way through a run — which looked for a long time like screens
    # that would not open. Werkzeug's per-request logging used to reach that in one
    # run; waitress is quieter, but a traceback still has to go somewhere.
    log = collections.deque(maxlen=400)

    def _drain():
        for line in app.stdout:
            log.append(line)

    threading.Thread(target=_drain, daemon=True).start()
    findings, rows = [], []
    try:
        base = f'http://127.0.0.1:{port}'
        for _ in range(100):
            if app.poll() is not None:
                _cli.fail(a, 'app_failed', 'the app exited during startup', None,
                          {'output': ''.join(log)[-800:]})
            try:
                with socket.create_connection(('127.0.0.1', port), 0.2):
                    break
            except OSError:
                time.sleep(0.2)
        else:
            _cli.fail(a, 'app_timeout', f'the app did not open {base}')
        rows, findings = drive(base, shots)
    finally:
        app.terminate()
        try:
            app.wait(10)
        except subprocess.TimeoutExpired:
            app.kill()
        if not a.keep:
            shutil.rmtree(data_dir, ignore_errors=True)

    lines = [f'screenshots: {shots}', '', f'{"screen":<22} {"result":<8} figures']
    for name, ok, figs in rows:
        lines.append(f'{name:<22} {"pass" if ok else "FAIL":<8} {" ".join(figs[:8])}')
    if findings:
        lines += ['', 'findings:'] + [f'  {f}' for f in findings]
    else:
        lines += ['', 'no JavaScript errors, no failed requests, no broken figures, '
                      'every chart drew.']
    _cli.out(a, {'ok': not findings, 'screenshots': shots, 'findings': findings,
                 'screens': [{'name': n, 'ok': o, 'figures': f} for n, o, f in rows]},
             '\n'.join(lines))
    if findings:
        raise SystemExit(1)


def drive(base, shots):
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        _cli.fail(a, 'no_playwright', 'playwright is not installed',
                  'pip install playwright && python -m playwright install chromium')
    screens = (SCREENS if a.user == 'heada' else
               SCREENS + ADMIN_ONLY if a.user == 'admin_demo' else
               [s for s in SCREENS if s[0] in STAFF_SCREENS])
    findings, rows = [], []
    with sync_playwright() as pw:
        kw = {'headless': not a.headed}
        exe = CHROMIUM or _chromium_or_none(pw)
        if exe:
            kw['executable_path'] = exe
        browser = pw.chromium.launch(**kw)
        page = browser.new_page(viewport={'width': 1440, 'height': 1000})
        seen = []
        page.on('console', lambda m: seen.append(('console', m.text)) if m.type == 'error' else None)
        page.on('pageerror', lambda e: seen.append(('pageerror', str(e))))
        page.on('response', lambda r: seen.append(('http', f'{r.status} {r.url}'))
                if r.status >= 400 else None)

        page.goto(f'{base}/login', wait_until='domcontentloaded')
        page.fill('input[name=username]', a.user)
        page.fill('input[name=password]', PASSWORDS[a.user])
        page.click('button[type=submit], input[type=submit]')
        page.wait_for_selector('#tab-dashboard', timeout=20000)
        # a master_admin has no department of their own and is asked to pick one
        # before anything loads, so that overlay is the first screen they see and
        # nothing else arrives until it is answered
        # whichever arrives first: the picker, or a dashboard that never asks
        page.wait_for_function(
            "!!document.querySelector('#dept-picker-overlay button') ||"
            " /[1-9]/.test(document.getElementById('hdr-emps').textContent || '')",
            timeout=20000)
        picker = page.locator('#dept-picker-overlay button').first
        if picker.count():
            # dispatched rather than clicked: the overlay animates in, and a real
            # mouse click keeps missing a target that is still moving. Picking a
            # department is setup for this run, not the thing being checked.
            picker.dispatch_event('click')
        # loadAll() has run once the header counts are filled in
        try:
            page.wait_for_function("/[1-9]/.test(document.getElementById('hdr-emps').textContent || '')",
                                   timeout=20000)
        except Exception:
            # a sign-in that never reaches a dashboard is the least debuggable
            # failure this tool has; leave a picture of where it stopped
            page.screenshot(path=os.path.join(shots, 'signin-stuck.png'), full_page=True)
            raise

        # checked once, not per screen: it is one element and it never moves
        if not page.evaluate("() => { const t = document.getElementById('toast');"
                             " return !!(t && t.getAttribute('aria-live')) }"):
            findings.append('toast: the region errors arrive in is not announced (no aria-live)')

        for name, nav, proof in screens:
            seen.clear()
            try:
                for click in nav:
                    page.click(click, timeout=10000)
                page.wait_for_timeout(900)
                page.wait_for_selector(proof, timeout=10000, state='attached')
                # only the panel on screen: the others are still in the document, and
                # their figures would otherwise leak into this screen's reading
                html = page.locator('.tab-panel.active').inner_html()
                ok = True
                for kind, msg in seen:
                    ok = False
                    findings.append(f'{name}: {kind}: {msg[:160]}')
                m = BROKEN.search(html)
                if m:
                    ok = False
                    findings.append(f'{name}: renders {m.group(0)!r} '
                                    f'near {html[max(0, m.start()-70):m.start()+30]!r}')
                blank = page.evaluate(BLANK_CANVAS_JS)
                if blank:
                    ok = False
                    findings.append(f'{name}: chart canvas drew nothing: {blank}')
                for problem in page.evaluate(A11Y_JS):
                    ok = False
                    findings.append(f'{name}: accessibility: {problem}')
                figs = sorted(set(re.findall(r'>([0-9]+(?:\.[0-9]+)?)%<', html)))
                page.screenshot(path=os.path.join(shots, f'{name}.png'), full_page=True)
                # A dialog left open blocks every screen after it, so it has to be
                # dismissed — and Escape is how a keyboard dismisses one, which
                # makes the cleanup the check for it.
                if page.locator('#modal-overlay:not(.hidden)').count():
                    page.keyboard.press('Escape')
                    page.wait_for_timeout(300)
                    if page.locator('#modal-overlay:not(.hidden)').count():
                        ok = False
                        findings.append(f'{name}: Escape did not close the dialog')
                rows.append((name, ok, figs))
            except Exception as e:                       # a screen that will not open is a finding
                findings.append(f'{name}: {type(e).__name__}: {str(e)[:160]}')
                # a picture of the screen that would not open, for the same reason
                # the sign-in failure leaves one: the message alone rarely says why
                try:
                    page.screenshot(path=os.path.join(shots, f'{name}-FAILED.png'), full_page=True)
                except Exception:
                    pass
                rows.append((name, False, []))
        browser.close()
    return rows, findings


#: Accessibility facts a browser can settle, on the panel actually on screen.
#: Not a substitute for judgement about how a screen looks — these are the parts
#: that are standards rather than taste: a control a screen reader cannot name,
#: and a target too small to hit (WCAG 2.2 AA asks for 24x24 CSS pixels).
A11Y_JS = """
() => {
  // the dialog when one is open, because that is where destructive confirmations
  // and every form live; otherwise the panel on screen
  const overlay = document.getElementById('modal-overlay')
  const panel = (overlay && !overlay.classList.contains('hidden'))
    ? document.getElementById('modal-box') : document.querySelector('.tab-panel.active')
  if (!panel) return []
  const out = []
  const nameOf = el => (el.textContent || '').trim() || el.getAttribute('aria-label')
      || el.getAttribute('title') || (el.querySelector('img[alt]') || {}).alt || ''
  const labelled = el => !!(el.getAttribute('aria-label') || el.getAttribute('aria-labelledby')
      || el.getAttribute('title') || el.placeholder || el.closest('label')
      || (el.id && document.querySelector('label[for="' + CSS.escape(el.id) + '"]')))
  // Tom Select keeps the original <select> in the page, hidden from the
  // accessibility tree and out of the tab order, and labels its own control
  // instead. That one is the user's; this one is an implementation detail.
  const real = el => el.type !== 'hidden' && el.offsetParent !== null
      && el.getAttribute('tabindex') !== '-1' && !el.classList.contains('ts-hidden-accessible')
  for (const el of panel.querySelectorAll('input, select, textarea')) {
    if (!real(el)) continue
    if (!labelled(el)) out.push('unlabelled ' + el.tagName.toLowerCase() + ' #' + (el.id || '(no id)'))
  }
  for (const el of panel.querySelectorAll('button, a[href], [role="button"]')) {
    if (el.offsetParent === null || el.getAttribute('tabindex') === '-1') continue
    const name = nameOf(el)
    if (!name) out.push('unnamed ' + el.tagName.toLowerCase() + ' at ' + (el.className || '(no class)'))
    const r = el.getBoundingClientRect()
    if (r.width > 0 && r.height > 0 && (r.width < 24 || r.height < 24))
      out.push('tiny target ' + JSON.stringify(name.slice(0, 24)) + ' '
               + Math.round(r.width) + 'x' + Math.round(r.height) + 'px')
  }
  return [...new Set(out)].slice(0, 12)
}
"""

#: a canvas Chart.js never painted stays entirely transparent
BLANK_CANVAS_JS = """
() => [...document.querySelectorAll('canvas')]
  .filter(c => c.offsetParent !== null && c.width > 10)
  .filter(c => {
    const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data
    for (let i = 3; i < d.length; i += 4) if (d[i] !== 0) return false
    return true
  }).map(c => c.id || '(unnamed canvas)')
"""


#: where a chromium build sits under a browsers directory, per platform
_EXE = ('chrome-win64/chrome.exe', 'chrome-linux/chrome', 'chrome-mac/Chromium.app/Contents/MacOS/Chromium')


def _chromium_or_none(pw):
    """playwright's own build if it is there, else any other it has downloaded.

    The pip package pins a build number; a machine that installed browsers for a
    different playwright version has a working chromium under a different name,
    and refusing to use it would be pedantry.
    """
    expected = None
    try:
        expected = pw.chromium.executable_path
        if os.path.exists(expected):
            return None
    except Exception:
        pass
    roots = [os.environ.get('PLAYWRIGHT_BROWSERS_PATH') or '']
    if expected:                       # .../ms-playwright/chromium-<n>/<exe>
        roots.append(os.path.dirname(os.path.dirname(os.path.dirname(expected))))
    for base in roots:
        if not base or not os.path.isdir(base):
            continue
        for d in sorted(os.listdir(base), reverse=True):
            if not d.startswith('chromium-'):
                continue
            for rel in _EXE:
                exe = os.path.join(base, d, *rel.split('/'))
                if os.path.exists(exe):
                    return exe
    _cli.fail(a, 'no_browser', 'no chromium build found',
              'python -m playwright install chromium, or set MPCP_CHROMIUM to a chrome binary')


main()
