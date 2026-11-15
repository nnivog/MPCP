"""Shared CLI contract for every tools/*.py script (plan 0.13).

  --data-dir DIR   (default: MPCP_DATA_DIR or ./data, as config.py)
  --json           machine-readable output on stdout
  exit 0 success, 1 operational failure, 2 usage error, 3 needs review
  (findings a person must look at); errors go to stderr
  destructive actions need --yes and never prompt when stdin is not a TTY
"""
import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.print_usage(sys.stderr)
        print(f'{self.prog}: usage error: {message}', file=sys.stderr)
        sys.exit(2)


def parser(description):
    p = Parser(description=description)
    p.add_argument('--data-dir', help='data directory (default: MPCP_DATA_DIR or ./data)')
    p.add_argument('--json', action='store_true', help='print JSON on stdout')
    return p


def load_config(args):
    if args.data_dir:
        os.environ['MPCP_DATA_DIR'] = os.path.abspath(args.data_dir)
    import config
    try:
        cfg = config.load()
    except config.ConfigError as e:
        fail(args, e.code, e.message, e.fix)
    cfg.ensure_dirs()
    return cfg


def require_yes(args, what):
    """Destructive actions need --yes. There is no interactive prompt, so a tool
    never blocks waiting for input (stdin closed, CI, Windows NUL)."""
    if getattr(args, 'yes', False):
        return
    print(f'error: {what}. This is destructive; re-run with --yes', file=sys.stderr)
    sys.exit(2)


def out(args, data, text):
    if args.json:
        print(json.dumps(data, indent=2, default=str))
    else:
        print(text)


def fail(args, code, message, fix=None, details=None):
    if getattr(args, 'json', False):
        print(json.dumps({'ok': False, 'code': code, 'message': message, 'fix': fix, 'details': details or {}},
                         default=str))
    print(f'error [{code}]: {message}', file=sys.stderr)
    if fix:
        print(f'  fix: {fix}', file=sys.stderr)
    for k, v in (details or {}).items():
        print(f'  {k}: {v}', file=sys.stderr)
    sys.exit(1)


def usage(prog, message):
    """Exit 2: the command line itself is wrong (plan C.9)."""
    print(f'{prog}: usage error: {message}', file=sys.stderr)
    sys.exit(2)


NEEDS_REVIEW = 3  # findings a person must look at (probe --strict, refresh needs_review; plan C.9)


def app_running(cfg):
    from database import core
    return core.FileLock(cfg.APP_LOCK).held_elsewhere()
