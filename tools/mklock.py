"""Build a hashed lock from a pip install report, with every distribution's hash
for the pinned version -- so the same lock installs on Linux and on Windows."""
import json, sys, urllib.request

def files_for(name, version):
    url = f'https://pypi.org/pypi/{name}/{version}/json'
    req = urllib.request.Request(url, headers={'User-Agent': 'pip-lock-builder'})
    with urllib.request.urlopen(req, timeout=30) as r:
        data = json.load(r)
    out = sorted({f['digests']['sha256'] for f in data['urls'] if f['digests'].get('sha256')})
    if not out:
        raise SystemExit(f'no sha256 for {name}=={version}')
    return out

report, out_path, source = sys.argv[1], sys.argv[2], sys.argv[3]
pkgs = sorted(((i['metadata']['name'], i['metadata']['version'])
               for i in json.load(open(report, encoding='utf-8'))['install']),
              key=lambda p: p[0].lower())
lines = [
    '# Hashed lock for MPCP. Do not edit by hand.',
    f'#   resolved for Python 3.11 (the version the Dockerfile ships and CI runs) from {source}',
    '#   every published distribution of each pinned version is hashed, so one lock',
    '#   installs on Linux and on Windows.',
    '# Regenerate after changing ' + source + ':',
    '#   python -m pip install --dry-run --ignore-installed --report r.json \\',
    f'#       --python-version 3.11 --only-binary=:all: --target /tmp/x -r {source}',
    '#   python tools/mklock.py r.json ' + out_path + ' ' + source,
    '# Install with:  pip install --require-hashes -r ' + out_path,
    '',
]
for name, version in pkgs:
    hs = files_for(name, version)
    lines.append(f'{name}=={version} \\')
    lines.extend(f'    --hash=sha256:{h} \\' for h in hs[:-1])
    lines.append(f'    --hash=sha256:{hs[-1]}')
open(out_path, 'w', encoding='utf-8', newline='\n').write('\n'.join(lines) + '\n')
print(f'{out_path}: {len(pkgs)} packages')
