"""Multi-bot coordination for Pi Desktop.

Every launch of ``desktop.py`` is its own mascot process with its own Pi RPC
session. This module coordinates the shared desktop resources between those
processes (state lives in ``%LOCALAPPDATA%/PiDesktop``):

- ``bots.json``      registry of running bots (pid -> slot/session), used to
                     give each new bot its own non-overlapping cascade slot and
                     to prune bots that exited.
- ``active_bot.json`` the one bot that currently owns the microphone wake word,
                     the global ``//`` gesture, and Escape handling.  The newest
                     launch and any clicked mascot becomes active; when the
                     active bot quits, a surviving bot takes over.

All file mutations happen under a tiny lock file so simultaneous launches
cannot pick the same slot or lose registry entries.
"""

from __future__ import annotations

import ctypes as c
from contextlib import contextmanager
import json
import os
from pathlib import Path
import time

DEFAULT_CANVAS_W = 360
DEFAULT_CANVAS_H = 214
STEP_X = 200
STEP_Y = 220


def base_dir() -> Path:
    return Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "PiDesktop"


def pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        from ctypes import wintypes as w

        kernel = c.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.restype = w.HANDLE
        kernel.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
        kernel.GetExitCodeProcess.restype = w.BOOL
        kernel.GetExitCodeProcess.argtypes = [w.HANDLE, c.POINTER(w.DWORD)]
        kernel.CloseHandle.argtypes = [w.HANDLE]
        handle = kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        try:
            code = w.DWORD()
            if not kernel.GetExitCodeProcess(handle, c.byref(code)):
                return False
            return code.value == 259  # STILL_ACTIVE
        finally:
            kernel.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def slot_position(slot: int, screen_w: int, screen_h: int,
                  canvas_w: int = DEFAULT_CANVAS_W, canvas_h: int = DEFAULT_CANVAS_H) -> tuple[int, int]:
    """Bottom-right anchored grid: slot 0 is the classic home spot, then slots
    march leftwards along the bottom row and wrap upwards on full rows."""
    home_x = max(8, int(screen_w) - canvas_w - 24)
    home_y = max(8, int(screen_h) - canvas_h - 72)
    cols = max(1, (home_x - 8) // STEP_X + 1)
    rows = max(1, (home_y - 8) // STEP_Y + 1)
    slot = max(0, int(slot)) % (cols * rows)
    row, col = divmod(slot, cols)
    return max(8, home_x - col * STEP_X), max(8, home_y - row * STEP_Y)


@contextmanager
def _lock(path: Path, timeout: float = 2.0):
    """Best-effort cross-process lock (msvcrt on Windows, no-op elsewhere)."""
    handle = None
    locked = False
    if os.name == "nt":
        try:
            import msvcrt

            path.parent.mkdir(parents=True, exist_ok=True)
            if not path.exists():
                try:
                    path.write_bytes(b"\0")
                except Exception:
                    pass
            handle = open(path, "r+b")
            deadline = time.monotonic() + timeout
            while True:
                try:
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    locked = True
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        break
                    time.sleep(0.02)
        except Exception:
            handle = None
    try:
        yield
    finally:
        if handle is not None:
            try:
                if locked:
                    import msvcrt

                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            except Exception:
                pass
            try:
                handle.close()
            except Exception:
                pass


def _read_json(path: Path, default):
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else default
    except Exception:
        return default


def _write_json(path: Path, data) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + f".{os.getpid()}.tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        os.replace(tmp, path)
    except Exception:
        pass


class Coordinator:
    """Per-process participation in the multi-bot desktop."""

    def __init__(self, *, pid: int | None = None, directory: str | Path | None = None,
                 session_id: str = "") -> None:
        self.pid = int(pid or os.getpid())
        self.dir = Path(directory) if directory is not None else base_dir()
        self.session_id = session_id
        self.registry_path = self.dir / "bots.json"
        self.active_path = self.dir / "active_bot.json"
        self.lock_path = self.dir / "bots.lock"
        self.slot = 0
        self.active = False
        self.register()

    # ---- registry ----
    def _prune(self, bots: dict) -> dict:
        clean = {}
        for key, entry in bots.items():
            try:
                pid = int(key)
            except Exception:
                continue
            if pid != self.pid and not pid_alive(pid):
                continue
            clean[str(pid)] = entry if isinstance(entry, dict) else {}
        return clean

    def register(self) -> int:
        with _lock(self.lock_path):
            data = _read_json(self.registry_path, {})
            bots = self._prune(data.get("bots") if isinstance(data.get("bots"), dict) else {})
            used = set()
            for entry in bots.values():
                try:
                    used.add(int(entry.get("slot", -1)))
                except Exception:
                    pass
            slot = None
            preferred = os.environ.get("PI_DESKTOP_SLOT")
            if preferred is not None:
                try:
                    candidate = int(preferred)
                    if candidate >= 0 and candidate not in used:
                        slot = candidate
                except Exception:
                    pass
            if slot is None:
                slot = 0
                while slot in used:
                    slot += 1
            bots[str(self.pid)] = {
                "slot": slot,
                "session": self.session_id,
                "started": time.time(),
                "pid": self.pid,
            }
            _write_json(self.registry_path, {"bots": bots})
            self.slot = slot
        return slot

    def unregister(self) -> None:
        with _lock(self.lock_path):
            data = _read_json(self.registry_path, {})
            bots = self._prune(data.get("bots") if isinstance(data.get("bots"), dict) else {})
            bots.pop(str(self.pid), None)
            _write_json(self.registry_path, {"bots": bots})
            active = _read_json(self.active_path, {})
            try:
                if int(active.get("pid", 0)) == self.pid:
                    try:
                        self.active_path.unlink()
                    except FileNotFoundError:
                        pass
            except Exception:
                pass
        self.active = False

    def home_position(self, screen_w: int, screen_h: int,
                      canvas_w: int = DEFAULT_CANVAS_W, canvas_h: int = DEFAULT_CANVAS_H) -> tuple[int, int]:
        return slot_position(self.slot, screen_w, screen_h, canvas_w, canvas_h)

    # ---- active-bot election ----
    def claim_active(self) -> None:
        with _lock(self.lock_path):
            _write_json(self.active_path, {
                "pid": self.pid,
                "slot": self.slot,
                "session": self.session_id,
                "ts": time.time(),
            })
        self.active = True

    def check_active(self) -> bool:
        data = _read_json(self.active_path, {})
        try:
            pid = int(data.get("pid", 0))
        except Exception:
            pid = 0
        if pid == self.pid:
            self.active = True
            return True
        if pid and pid_alive(pid):
            self.active = False
            return False
        # Active bot vanished (or nobody claimed): take over atomically.
        with _lock(self.lock_path):
            data = _read_json(self.active_path, {})
            try:
                pid = int(data.get("pid", 0))
            except Exception:
                pid = 0
            if pid == self.pid:
                self.active = True
                return True
            if pid and pid_alive(pid):
                self.active = False
                return False
            _write_json(self.active_path, {
                "pid": self.pid,
                "slot": self.slot,
                "session": self.session_id,
                "ts": time.time(),
            })
            self.active = True
            return True
