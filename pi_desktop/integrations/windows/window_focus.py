"""Windows foreground and focus helpers for the mascot's input box."""

from __future__ import annotations

import ctypes as c
from ctypes import wintypes as w

user32 = c.WinDLL("user32", use_last_error=True)

user32.GetForegroundWindow.restype = w.HWND
user32.GetForegroundWindow.argtypes = []
user32.SetForegroundWindow.restype = w.BOOL
user32.SetForegroundWindow.argtypes = [w.HWND]
user32.SwitchToThisWindow.restype = None
user32.SwitchToThisWindow.argtypes = [w.HWND, w.BOOL]
user32.ShowWindow.restype = w.BOOL
user32.ShowWindow.argtypes = [w.HWND, c.c_int]
user32.IsWindow.restype = w.BOOL
user32.IsWindow.argtypes = [w.HWND]
user32.IsIconic.restype = w.BOOL
user32.IsIconic.argtypes = [w.HWND]
user32.GetParent.restype = w.HWND
user32.GetParent.argtypes = [w.HWND]
user32.GetWindowThreadProcessId.restype = w.DWORD
user32.GetWindowThreadProcessId.argtypes = [w.HWND, c.POINTER(w.DWORD)]
user32.AttachThreadInput.restype = w.BOOL
user32.AttachThreadInput.argtypes = [w.DWORD, w.DWORD, w.BOOL]
user32.BringWindowToTop.restype = w.BOOL
user32.BringWindowToTop.argtypes = [w.HWND]
user32.SetFocus.restype = w.HWND
user32.SetFocus.argtypes = [w.HWND]
user32.keybd_event.restype = None
user32.keybd_event.argtypes = [w.BYTE, w.BYTE, w.DWORD, c.c_void_p]

kernel32 = c.WinDLL("kernel32", use_last_error=True)
kernel32.GetCurrentThreadId.restype = w.DWORD


def foreground_window() -> int:
    try:
        return int(user32.GetForegroundWindow() or 0)
    except Exception:
        return 0


def top_level(child_id: int) -> int:
    try:
        return int(user32.GetParent(child_id) or child_id)
    except Exception:
        return int(child_id)


def focus_window(hwnd: int) -> bool:
    """Force ``hwnd`` to the foreground, bypassing Windows' foreground lock.

    A background process (pythonw) normally cannot call SetForegroundWindow.
    Attaching to the foreground thread's input queue and tapping ALT makes
    Windows treat the call as user-initiated, so focus actually moves.
    """
    if not hwnd:
        return False
    try:
        if not user32.IsWindow(hwnd):
            return False
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        else:
            user32.ShowWindow(hwnd, 5)  # SW_SHOW
        if int(user32.GetForegroundWindow() or 0) == hwnd:
            return True
        cur_tid = int(kernel32.GetCurrentThreadId())
        fg = user32.GetForegroundWindow()
        target_tid = int(user32.GetWindowThreadProcessId(hwnd, None) or 0)
        fg_tid = int(user32.GetWindowThreadProcessId(fg, None) or 0) if fg else 0
        attached = []
        for tid in (fg_tid, target_tid):
            if tid and tid != cur_tid and tid not in attached:
                if user32.AttachThreadInput(cur_tid, tid, True):
                    attached.append(tid)
        try:
            user32.BringWindowToTop(hwnd)
            user32.ShowWindow(hwnd, 5)
            user32.SetForegroundWindow(hwnd)
            if int(user32.GetForegroundWindow() or 0) != hwnd:
                # Synthetic ALT tap makes this process the "last input" owner.
                user32.keybd_event(0x12, 0, 0, None)
                user32.keybd_event(0x12, 0, 2, None)
                user32.BringWindowToTop(hwnd)
                user32.SetForegroundWindow(hwnd)
            user32.SetFocus(hwnd)
        finally:
            for tid in attached:
                user32.AttachThreadInput(cur_tid, tid, False)
        if int(user32.GetForegroundWindow() or 0) == hwnd:
            return True
        user32.SwitchToThisWindow(hwnd, True)
        return int(user32.GetForegroundWindow() or 0) == hwnd
    except Exception:
        return False


def restore_foreground(hwnd: int) -> None:
    if not hwnd:
        return
    try:
        if user32.IsWindow(hwnd):
            user32.SetForegroundWindow(hwnd)
    except Exception:
        pass
