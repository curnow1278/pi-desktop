"""Active Windows keyboard language selection for voice recognition."""

from __future__ import annotations

import ctypes as c
from ctypes import wintypes as w

# Windows primary language ids (LANGID & 0x3ff).
MODEL_BY_PRIMARY = {
    0x09: "en",  # English
    0x04: "zh",  # Chinese (Mandarin model; covers common zh-* layouts)
}
LABELS = {"en": "English", "zh": "中文"}


def model_language(langid: int) -> str:
    primary = int(langid) & 0x3FF
    return MODEL_BY_PRIMARY.get(primary, "en")


def language_label(language: str) -> str:
    return LABELS.get(language, LABELS["en"])


def active_keyboard_layout() -> int:
    """Return the LANGID of the foreground window's active keyboard layout.

    Like Win+H, this follows the foreground app's current input language rather
    than the system default. Falls back to the calling thread's layout, then 0.
    """
    try:
        user = c.WinDLL("user32", use_last_error=True)
        user.GetForegroundWindow.restype = w.HWND
        user.GetForegroundWindow.argtypes = []
        user.GetWindowThreadProcessId.restype = w.DWORD
        user.GetWindowThreadProcessId.argtypes = [w.HWND, c.POINTER(w.DWORD)]
        user.GetKeyboardLayout.restype = w.HKL
        user.GetKeyboardLayout.argtypes = [w.DWORD]
        hwnd = user.GetForegroundWindow()
        thread_id = user.GetWindowThreadProcessId(hwnd, None) if hwnd else 0
        hkl = user.GetKeyboardLayout(thread_id) if thread_id else user.GetKeyboardLayout(0)
        return int(hkl or 0) & 0xFFFF
    except Exception:
        return 0


def active_model_language() -> str:
    return model_language(active_keyboard_layout())
