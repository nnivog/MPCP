"""MPCP as a Windows desktop application.

    python desktop.py            # run it from a checkout
    MPCP.exe                     # the frozen build (tools/build_windows.py)

It is the same Flask application served by the same production WSGI server; the
only thing this file adds is a window to put it in, and the three things a frozen,
console-less build has to settle before the app may start:

  1. **Where the data lives.** `config.APP_ROOT` is `dirname(__file__)`, which in a
     PyInstaller bundle is the temporary folder the exe unpacks itself into and
     deletes on exit. Defaulting there would throw away every database on close,
     so the data directory is pinned to %LOCALAPPDATA%\\MPCP\\data before config
     is imported. An MPCP_DATA_DIR already in the environment still wins.
  2. **Where the output goes.** A windowed build has no console: `sys.stdout` is
     None and the first `print()` in startup would raise. Both streams go to a
     log file in the data directory, which is also the only place to look when
     the window does not appear.
  3. **Which port.** A fixed port collides with whatever else the machine runs,
     so one is taken from the OS and handed to both the server and the window.
"""
import os
import socket
import sys
import threading
import time


def data_dir():
    """%LOCALAPPDATA%\\MPCP\\data, or whatever the environment already names."""
    env = os.environ.get('MPCP_DATA_DIR', '').strip()
    if env:
        return os.path.abspath(env)
    base = os.environ.get('LOCALAPPDATA') or os.path.expanduser('~')
    return os.path.join(base, 'MPCP', 'data')


def free_port():
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


def open_log(path):
    """Stdout and stderr for a build that has no console.

    Line buffered, because the interesting line is always the last one written
    before whatever went wrong.
    """
    os.makedirs(os.path.dirname(path), exist_ok=True)
    f = open(path, 'a', encoding='utf-8', buffering=1, errors='replace')
    sys.stdout = sys.stderr = f
    print(f'\n=== MPCP started {time.strftime("%Y-%m-%d %H:%M:%S")} ===')
    return f


def wait_for(port, timeout=60):
    """True once the server answers, False if it never does."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with socket.create_connection(('127.0.0.1', port), 0.3):
                return True
        except OSError:
            time.sleep(0.2)
    return False


def main():
    dd = data_dir()
    os.environ['MPCP_DATA_DIR'] = dd
    os.environ.setdefault('MPCP_HOST', '127.0.0.1')
    port = int(os.environ.get('MPCP_PORT') or free_port())
    os.environ['MPCP_PORT'] = str(port)
    log = open_log(os.path.join(dd, 'logs', 'desktop.log'))
    print(f'data: {dd}\nport: {port}')

    # imported only now: config reads MPCP_DATA_DIR at import time
    import webview
    from bootstrap_users import ensure_desktop_users
    import app as mpcp

    ensure_desktop_users(mpcp.CFG)

    def serve():
        try:
            from waitress import serve as wsgi
            wsgi(mpcp.app, host=mpcp.CFG.HOST, port=port,
                 threads=mpcp.CFG.THREADS, ident='MPCP')
        except Exception as e:                       # noqa: BLE001
            print(f'server stopped: {e!r}')

    threading.Thread(target=serve, daemon=True, name='mpcp-wsgi').start()
    if not wait_for(port):
        print('the server did not open; see the lines above')
        raise SystemExit(1)

    webview.create_window('MPCP — Sipradi Trading Pvt. Ltd.',
                          f'http://127.0.0.1:{port}/',
                          width=1440, height=920, min_size=(900, 600),
                          confirm_close=True)
    webview.start()
    print('window closed')
    log.flush()


if __name__ == '__main__':
    main()
