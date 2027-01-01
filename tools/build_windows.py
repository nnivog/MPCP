"""Freeze MPCP into a windowed Windows application.

    python tools/build_windows.py [--clean] [--onefile]

Produces `dist/MPCP/MPCP.exe` (a folder build, the default) or
`dist/MPCP.exe` with --onefile. Run it from the project root.

Two things in this application resist freezing, and both are handled here rather
than by changing the code they affect:

  * **Migrations are discovered from the filesystem.**
    `database/migrations/__init__.py` does `os.listdir` on its own directory and
    then `importlib.import_module` on each match. A frozen build has neither the
    directory nor the modules unless told: every migration is therefore added
    twice, once as a data file so `listdir` sees the name and once as a hidden
    import so the import succeeds. Discovering them any other way would mean
    changing how migrations work to suit the packaging, which is backwards.

  * **index.html is read at runtime**, not imported, so it is a data file too.

The data directory is not bundled: `desktop.py` pins it to %LOCALAPPDATA%\\MPCP
before config is imported, because the bundle's own folder is temporary.
"""
import argparse
import datetime
import os
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MIGRATIONS = os.path.join(ROOT, 'database', 'migrations')

#: pywebview picks a backend at runtime; PyInstaller cannot see that choice.
#: These three are the Windows ones — WinForms hosting Edge WebView2, with MSHTML
#: as the old fallback.
WEBVIEW_BACKENDS = [
    'webview.platforms.winforms',
    'webview.platforms.edgechromium',
    'webview.platforms.mshtml',
]

#: pywebview also ships Qt and GTK backends for Linux and macOS. Collecting its
#: submodules wholesale pulls PyQt5 into a Windows build that can never use it —
#: tens of megabytes of toolkit behind a branch that does not run here.
DEAD_BACKENDS = ['PyQt5', 'PyQt6', 'PySide2', 'PySide6', 'gi', 'gtk', 'qtpy']


def migration_modules():
    """Every m####_*.py, as a dotted module name."""
    out = []
    for fn in sorted(os.listdir(MIGRATIONS)):
        if fn.startswith('m') and fn.endswith('.py'):
            out.append(f'database.migrations.{fn[:-3]}')
    if not out:
        raise SystemExit('no migrations found: run this from the project root')
    return out


def build(clean, onefile):
    mods = migration_modules()
    users = os.path.join(ROOT, 'desktop_users.json')
    if not os.path.exists(users):
        print(f'warning: no {os.path.basename(users)} — the build will ship with no accounts.\n'
              f'         copy desktop_users.example.json and set the initial passwords.')
    args = [
        sys.executable, '-m', 'PyInstaller',
        '--name', 'MPCP',
        '--noconfirm',
        '--icon', os.path.join(ROOT, 'assets', 'mpcp.ico'),
        '--windowed',                      # no console: desktop.py logs to a file
        '--onefile' if onefile else '--onedir',
        # read at runtime, so they travel as data
        '--add-data', f'{os.path.join(ROOT, "index.html")}{os.pathsep}.',
        '--add-data', f'{MIGRATIONS}{os.pathsep}database/migrations',
        '--hidden-import', 'waitress',
        # nepali_datetime reads data/calendar_bs.csv at import time: the module
        # alone is not enough, and without the csv the BS calendar - and so every
        # period key in the application - cannot be built at all.
        '--collect-data', 'nepali_datetime',
        '--hidden-import', 'nepali_datetime',
    ]
    for m in DEAD_BACKENDS:
        args += ['--exclude-module', m]
    if os.path.exists(users):
        args += ['--add-data', f'{users}{os.pathsep}.']
    for m in mods + WEBVIEW_BACKENDS:
        args += ['--hidden-import', m]
    if clean:
        args.append('--clean')
    args.append(os.path.join(ROOT, 'desktop.py'))

    print(f'freezing {len(mods)} migrations as data + hidden imports')
    print(' '.join(args[:6]), '...')
    r = subprocess.run(args, cwd=ROOT)
    if r.returncode:
        raise SystemExit(r.returncode)
    out = os.path.join(ROOT, 'dist', 'MPCP.exe' if onefile else os.path.join('MPCP', 'MPCP.exe'))
    print(f'\nbuilt: {out}')
    if os.path.exists(out):
        print(f'size:  {os.path.getsize(out) / 1e6:.1f} MB')
    return out


SHORTCUT_PS1 = r"""# Put MPCP on the Start Menu and the Desktop.
#   right-click > Run with PowerShell     (or: powershell -ExecutionPolicy Bypass -File Install-MPCP.ps1)
# It copies nothing and writes nothing outside your own profile: the application
# runs from wherever this folder is, so move the folder and re-run this to update
# the shortcuts. To remove MPCP, delete the folder and the two shortcuts.
$ErrorActionPreference = 'Stop'
$here   = Split-Path -Parent $MyInvocation.MyCommand.Definition
$target = Join-Path $here 'MPCP.exe'
if (-not (Test-Path $target)) { throw "MPCP.exe is not beside this script ($here)" }

$ws = New-Object -ComObject WScript.Shell
foreach ($dir in @([Environment]::GetFolderPath('Desktop'),
                   (Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs'))) {
  $lnk = $ws.CreateShortcut((Join-Path $dir 'MPCP.lnk'))
  $lnk.TargetPath       = $target
  $lnk.WorkingDirectory = $here
  $lnk.IconLocation     = $target
  $lnk.Description      = 'MPCP - Sipradi Trading Pvt. Ltd.'
  $lnk.Save()
  Write-Host "shortcut: $(Join-Path $dir 'MPCP.lnk')"
}
Write-Host ''
Write-Host 'Your data lives in:' (Join-Path $env:LOCALAPPDATA 'MPCP\data')
Write-Host 'That folder is what to back up, and it survives replacing this one.'
"""

README = r"""MPCP - Sipradi Trading Pvt. Ltd.

RUN IT
  Double-click MPCP.exe. It opens in its own window; there is no console and no
  browser tab. The first start applies database migrations and may take a few
  seconds longer than the rest.

PUT IT ON THE START MENU
  Right-click Install-MPCP.ps1 > Run with PowerShell. It only creates two
  shortcuts pointing here; nothing is installed and nothing is copied.

YOUR DATA
  %LOCALAPPDATA%\MPCP\data
  Databases, backups, evidence files and logs. It is NOT inside this folder, so
  replacing this folder with a newer build keeps every record. That path is what
  to back up.

IF THE WINDOW DOES NOT APPEAR
  %LOCALAPPDATA%\MPCP\data\logs\desktop.log
  A windowed build has no console, so every message and every traceback goes
  there. The last lines say what happened.

FIRST SIGN-IN
  The accounts shipped with this build must each set a new password before they
  can do anything else. That is deliberate.

WINDOWS SMARTSCREEN
  This build is not code-signed, so Windows may warn the first time on a machine
  it has not seen it on: More info > Run anyway.
"""


def package(built_dir):
    """A portable zip plus a shortcut script, in place of an installer.

    A real MSI would want Inno Setup or WiX on the build machine, and neither is
    installed here. This gives what an installer gives that matters — shortcuts
    and a place to put it — without asking anyone to install a toolchain, and it
    is honest about being a folder you move rather than something in Programs
    and Features.
    """
    open(os.path.join(built_dir, 'Install-MPCP.ps1'), 'w',
         encoding='utf-8-sig', newline='\r\n').write(SHORTCUT_PS1)
    open(os.path.join(built_dir, 'README.txt'), 'w',
         encoding='utf-8', newline='\r\n').write(README)
    stamp = datetime.date.today().strftime('%Y%m%d')
    base = os.path.join(ROOT, 'dist', f'MPCP-{stamp}-win64')
    zip_path = shutil.make_archive(base, 'zip', root_dir=os.path.dirname(built_dir),
                                   base_dir=os.path.basename(built_dir))
    print(f'package: {zip_path}  ({os.path.getsize(zip_path) / 1e6:.1f} MB)')
    return zip_path


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--clean', action='store_true', help='discard PyInstaller caches first')
    p.add_argument('--onefile', action='store_true', help='one exe instead of a folder')
    p.add_argument('--package', action='store_true',
                   help='also write the shortcut script and a distributable zip')
    a = p.parse_args()
    if a.clean:
        for d in ('build', 'dist'):
            shutil.rmtree(os.path.join(ROOT, d), ignore_errors=True)
    out = build(a.clean, a.onefile)
    if a.package:
        if a.onefile:
            raise SystemExit('--package expects the folder build: drop --onefile')
        package(os.path.dirname(out))
