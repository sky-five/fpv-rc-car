"""
Clean shutdown without consoles. launch.py runs with no window, so Ctrl+C-style signals
can't reach its children. Instead a child stops when either
  * the launcher creates its stop file (.rccar/stop-<launcher pid>), or
  * the launcher process is gone (crashed / killed).
Both paths let the wheel reader send its neutral packets on the way out.
"""

import ctypes
import os
import sys
import time

from . import config


def stop_file(pid):
    return os.path.join(config.STATE_DIR, f"stop-{pid}")


class StopSignal:
    def __init__(self):
        self.pid = int(os.environ.get("RC_LAUNCHER_PID") or 0)
        self._next = 0.0
        self._set = False
        self._handle = None
        if self.pid and sys.platform == "win32":
            k = ctypes.windll.kernel32
            k.OpenProcess.restype = ctypes.c_void_p
            k.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint]
            self._handle = k.OpenProcess(0x00100000, False, self.pid)     # SYNCHRONIZE
            if not self._handle:
                self._set = True                     # already gone

    def is_set(self):
        """Cheap enough to call every loop: really checks 10x a second."""
        if self._set or not self.pid:
            return self._set
        now = time.monotonic()
        if now >= self._next:
            self._next = now + 0.1
            dead = bool(self._handle) and \
                ctypes.windll.kernel32.WaitForSingleObject(self._handle, 0) == 0
            self._set = dead or os.path.exists(stop_file(self.pid))
        return self._set
