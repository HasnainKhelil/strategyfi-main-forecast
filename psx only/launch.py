"""Double-click launcher: open an existing instance, or start a loopback server."""
import urllib.request
import webbrowser
import ctypes
import os
import threading
import time
from werkzeug.serving import make_server
from app import app

URL = 'http://127.0.0.1:5051'


def parent_guard():
    """Exit with the launcher when its Windows console parent disappears."""
    parent = os.getppid()
    while True:
        time.sleep(2)
        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, parent)
        if not handle:
            os._exit(0)
        ctypes.windll.kernel32.CloseHandle(handle)


threading.Thread(target=parent_guard, daemon=True).start()
try:
    with urllib.request.urlopen(URL + '/api/health', timeout=2) as response:
        running = b'psx-only-kronos' in response.read()
except Exception:
    running = False
if running:
    webbrowser.open(URL)
else:
    try:
        server = make_server('127.0.0.1', 5051, app, threaded=True)
    except (OSError, SystemExit):
        print('Port 5051 is already used by another app. Close that app and try again.')
        raise SystemExit(1)
    print('PSX Only is ready. Keep this window open while using the app.')
    print(URL)
    webbrowser.open(URL)
    server.serve_forever()
