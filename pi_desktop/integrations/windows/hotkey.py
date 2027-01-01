"""Global Alt+Slash detector for the Pi desktop mascot.

The listener only reads the slash and Alt key state through Win32. It does not
inject input, block keys, or log anything. Bare slashes still reach the focused
application.
"""

from __future__ import annotations

import ctypes as c
from ctypes import wintypes as w
import time

SLASH, DIVIDE = 0xBF, 0x6F
ALT_KEYS = (0x12, 0xA4, 0xA5)  # VK_MENU, VK_LMENU, VK_RMENU
MODIFIERS = (0x10, 0x11, 0x12, 0x5B, 0x5C)  # Shift, Ctrl, Alt, Windows keys
POLL_SECONDS = 0.02


class WindowsKeys:
    def __init__(self) -> None:
        user = c.WinDLL("user32", use_last_error=True)
        self.key_state = user.GetAsyncKeyState
        self.key_state.restype = c.c_short
        self.key_state.argtypes = [c.c_int]
        self.get_foreground = user.GetForegroundWindow
        self.get_foreground.restype = w.HWND
        self.get_foreground.argtypes = []
        self.get_window_pid = user.GetWindowThreadProcessId
        self.get_window_pid.restype = w.DWORD
        self.get_window_pid.argtypes = [w.HWND, c.POINTER(w.DWORD)]

    def down(self, key: int) -> bool:
        return bool(self.key_state(key) & 0x8000)

    def modified(self) -> bool:
        return any(self.down(key) for key in MODIFIERS)

    def alt_down(self) -> bool:
        return any(self.down(key) for key in ALT_KEYS)

    def slash_down(self) -> bool:
        return self.down(SLASH) or self.down(DIVIDE)

    def escape_down(self) -> bool:
        return self.down(0x1B)  # VK_ESCAPE

    def foreground(self) -> int:
        return int(self.get_foreground() or 0)

    def foreground_pid(self) -> int:
        hwnd = self.get_foreground()
        if not hwnd:
            return 0
        pid = w.DWORD(0)
        self.get_window_pid(hwnd, c.byref(pid))
        return int(pid.value)


class AltSlashListener:
    """Poll for Alt+/ and call ``on_hotkey`` at most once per press."""

    def __init__(self, on_hotkey, keys=None, clock=time.monotonic) -> None:
        self.on_hotkey = on_hotkey
        self.keys = keys or WindowsKeys()
        self.clock = clock
        self._held = False
        self._last_poll = 0.0

    def poll(self) -> bool:
        now = self.clock()
        if now - self._last_poll < POLL_SECONDS:
            return False
        self._last_poll = now
        slash = self.keys.slash_down()
        if not slash:
            self._held = False
            return False
        if self._held or not self.keys.alt_down():
            return False
        self._held = True
        self.on_hotkey()
        return True
