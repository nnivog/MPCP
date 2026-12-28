"""Write MPCP_TEST_RESULTS.md from a pytest --junitxml file plus the browser checklist.
python -m pytest --junitxml=junit.xml && python tools/make_test_report.py junit.xml [--browser checks.md]"""
import argparse
import datetime
import os
import xml.etree.ElementTree as ET

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
p = argparse.ArgumentParser(description=__doc__)
p.add_argument('junit')
p.add_argument('--browser', help='markdown file with the browser-check results')
a = p.parse_args()
root = ET.parse(a.junit).getroot()
cases = root.iter('testcase')
rows, counts = [], {'passed': 0, 'failed': 0, 'skipped': 0}
for c in cases:
    status = 'failed' if (c.find('failure') is not None or c.find('error') is not None) else \
        'skipped' if c.find('skipped') is not None else 'passed'
    counts[status] += 1
    rows.append((c.get('classname', '').split('.')[-1], c.get('name'), status, c.get('time', '')))
lines = [
    '# MPCP test results', '',
    f'Generated {datetime.datetime.now():%Y-%m-%d %H:%M} by `tools/make_test_report.py` from `pytest --junitxml`.', '',
    f"**{counts['passed']} passed, {counts['failed']} failed, {counts['skipped']} skipped.**", '',
    'Tests build fresh databases through the migration runner and use synthetic data only.', '',
    '| Module | Test | Result | Seconds |', '|---|---|---|---|']
lines += [f'| {m} | `{n}` | {s} | {float(t or 0):.2f} |' for m, n, s, t in rows]
if a.browser and os.path.exists(a.browser):
    lines += ['', open(a.browser, encoding='utf-8').read().strip()]
open(os.path.join(ROOT, 'MPCP_TEST_RESULTS.md'), 'w', encoding='utf-8').write('\n'.join(lines) + '\n')
print(f"MPCP_TEST_RESULTS.md: {counts}")
