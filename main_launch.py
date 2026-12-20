"""Start the main forecast app and stop it when its launcher closes."""
import ctypes
import os
import runpy
import threading
import time


def parent_guard():
    parent = os.getppid()
    while True:
        time.sleep(2)
        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, parent)
        if not handle:
            os._exit(0)
        ctypes.windll.kernel32.CloseHandle(handle)


threading.Thread(target=parent_guard, daemon=True).start()
runpy.run_path(os.path.join(os.path.dirname(__file__), 'strategyfi_app.py'), run_name='__main__')
