"""Push the application files to the HuggingFace Space (plan step 0.8).

Only git-tracked files are uploaded. The databases, the session signing key,
backups and the personal spreadsheets are untracked and gitignored, so they
cannot reach the Space by accident; the ignore list here only drops files the
running app does not need (tests, plans, CI).

Usage:
    python sync_to_hf.py --dry-run          # list what would be uploaded
    HF_TOKEN=... HF_SPACE_ID=owner/name python sync_to_hf.py

Exit codes: 0 success, 1 operational failure, 2 usage error.
"""
import argparse
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))

EXCLUDE_DIRS = ('tests/', '.github/')
EXCLUDE_FILES = {'.dockerignore', '.gitignore', '.env.example', 'requirements-dev.txt', 'sync_hf.yml'}
KEEP_MD = {'README.md', 'docs/errors.md'}          # the Space card and the error reference the app serves
# Never uploaded, whatever the ignore list says: a database, the signing key or a personal file.
FORBIDDEN = ('.db', '.db-journal', '.db-wal', '.key', '.zip', '.jpg', '.jpeg', '.png')


def tracked_files(root=ROOT):
    """Every file git tracks, so nothing untracked can be uploaded."""
    out = subprocess.run(['git', 'ls-files', '-z'], cwd=root, capture_output=True, text=True, check=True)
    return [p for p in out.stdout.split('\0') if p]


def ship(paths):
    """The tracked files the running Space needs."""
    keep = []
    for p in paths:
        if p.startswith(EXCLUDE_DIRS) or p in EXCLUDE_FILES:
            continue
        if p.endswith('.md') and p not in KEEP_MD:
            continue
        keep.append(p)
    return keep


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--space', default=os.environ.get('HF_SPACE_ID', ''), help='Space repo id, owner/name')
    ap.add_argument('--dry-run', action='store_true', help='list the files and exit without uploading')
    a = ap.parse_args(argv)

    files = ship(tracked_files())
    bad = [p for p in files if p.lower().endswith(FORBIDDEN)]
    if bad:
        print(f'refusing to upload: {", ".join(bad)}', file=sys.stderr)
        return 1

    if a.dry_run:
        print('\n'.join(files))
        print(f'{len(files)} files', file=sys.stderr)
        return 0

    if not a.space:
        print('HF_SPACE_ID is not set: pass --space owner/name or set the HF_SPACE_ID variable',
              file=sys.stderr)
        return 2
    token = os.environ.get('HF_TOKEN', '')
    if not token:
        print('HF_TOKEN is not set: add it as a repository secret', file=sys.stderr)
        return 2

    from huggingface_hub import HfApi
    sha = subprocess.run(['git', 'rev-parse', '--short', 'HEAD'], cwd=ROOT,
                         capture_output=True, text=True, check=True).stdout.strip()
    try:
        HfApi(token=token).upload_folder(
            folder_path=ROOT, repo_id=a.space, repo_type='space',
            allow_patterns=files,          # exact paths: nothing else is sent
            delete_patterns=['*'],         # and anything else already there is removed
            commit_message=f'Sync from GitHub {sha}')
    except Exception as e:                 # noqa: BLE001 - the CI log needs the reason, not a traceback
        print(f'upload failed: {type(e).__name__}: {e}', file=sys.stderr)
        return 1
    print(f'uploaded {len(files)} files to {a.space} at {sha}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
