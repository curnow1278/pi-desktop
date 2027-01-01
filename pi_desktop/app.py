"""Standalone Pi Desktop app.

Owns the mascot, the global Alt+/ listener, the microphone, and a dedicated Pi RPC
session. It is independent of any open coding TUI. Right-click the mascot to
open the dedicated session's history in a real Pi TUI; closing that TUI returns
control to the resident RPC assistant.
"""

from __future__ import annotations

import argparse
import ctypes as c
from ctypes import wintypes as w
import os
from pathlib import Path
import queue
import shutil
import subprocess
import sys
import threading
import time
import tkinter as tk

from pi_desktop.paths import APP_DIR, DATA_DIR, WORKSPACE_DIR
from pi_desktop.instances import Coordinator
from pi_desktop.features.chat.mascot import Mascot, log_line
from pi_desktop.features.setup.profile import load_settings
from pi_desktop.features.setup.wizard import run_setup
from pi_desktop.integrations.pi.rpc import Assistant, SESSION_DIR, new_session_id

# Multi-bot: every launch is its own bot process (no single-instance mutex).
# Coordinator assigns each bot a screen slot and elects the one active bot that
# owns the global // gesture and wake-word microphone.


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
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


def _launch_new_bot(existing_slot: int | None = None) -> subprocess.Popen:
    """Start another independent Pi Desktop bot process."""
    python_exe = Path(sys.executable)
    if python_exe.name.lower() == "python.exe":
        pythonw = python_exe.with_name("pythonw.exe")
        if pythonw.exists():
            python_exe = pythonw
    env = os.environ.copy()
    if existing_slot is not None:
        # A restart reuses the old bot's screen slot so the layout doesn't jump.
        env["PI_DESKTOP_SLOT"] = str(int(existing_slot))
    else:
        env.pop("PI_DESKTOP_SLOT", None)
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    if python_exe.name.lower() == "python.exe":
        flags |= getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return subprocess.Popen(
        [str(python_exe), str(APP_DIR / "desktop.py")],
        cwd=str(APP_DIR),
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
        creationflags=flags,
    )


class DesktopApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.events: queue.Queue = queue.Queue()
        self.session_id = new_session_id()
        self.coordinator = Coordinator(session_id=self.session_id)
        # Newest launched bot becomes the active one; older bots hand over the
        # microphone wake listener and Alt+/ hotkey on their next tick.
        self.coordinator.claim_active()
        self.assistant = Assistant(self._assistant_event, session_id=self.session_id)
        self.history_mode = False
        self.history_pending = False
        self.quitting = False
        self.mascot = Mascot(
            root,
            on_command=self._on_command,
            on_history=self.request_history,
            on_quit=self._on_quit,
            on_duplicate=self._on_duplicate,
            on_restart=self._on_restart,
            on_set_model=self._on_set_model,
            on_set_thinking=self._on_set_thinking,
            on_abort=self._on_abort,
            coordinator=self.coordinator,
        )
        root.after(120, self._poll_events)
        root.after(300, self._start_assistant)
        log_line(f"desktop started session={self.session_id} pid={os.getpid()} slot={self.coordinator.slot}")

    def _assistant_event(self, event):
        self.events.put(("assistant", event))

    def _start_assistant(self):
        if self.quitting:
            return
        try:
            self.assistant.start()
        except Exception as exc:
            log_line(f"assistant-start-error {type(exc).__name__}")
            self.mascot.post_event({"type": "error", "message": "Assistant could not start. Run Pi Desktop setup again."})

    def _poll_events(self):
        try:
            while True:
                kind, payload = self.events.get_nowait()
                if kind == "assistant":
                    self._handle_assistant(payload)
                elif kind == "history_closed":
                    self._on_history_closed()
                elif kind == "history_error":
                    self.history_mode = False
                    log_line(f"history-error {payload}")
                    self.mascot.post_event({"type": "error", "message": "Could not open history TUI"})
                    self._start_assistant()
        except queue.Empty:
            pass
        finally:
            if not self.quitting:
                self.root.after(60, self._poll_events)

    def _handle_assistant(self, event: dict):
        kind = event.get("type")
        if kind == "ready":
            self.mascot.post_event({"type": "state", "state": "idle"})
            self.mascot.post_event({"type": "notice", "message": "Ready — right-click to type or enable voice"})
            return
        if kind == "exited":
            log_line(f"rpc-exited code={event.get('code')}")
            message = "Assistant stopped unexpectedly" if event.get("was_ready") else "Assistant could not start. Run Pi Desktop setup again."
            self.mascot.post_event({"type": "error", "message": message})
            return
        if kind == "error":
            log_line("rpc-error")
            self.mascot.post_event({"type": "error", "message": str(event.get("message", "Assistant error"))})
            return
        self.mascot.post_event(event)
        if kind == "state" and event.get("state") == "idle" and self.history_pending:
            self.history_pending = False
            self.open_history()

    def _on_set_model(self, provider: str, model_id: str):
        self.assistant.set_model(provider, model_id)

    def _on_set_thinking(self, level: str):
        self.assistant.set_thinking(level)

    def _on_abort(self):
        if self.quitting:
            return
        self.assistant.abort()

    def _on_command(self, text: str):
        if self.history_mode:
            self.mascot.post_event({"type": "notice", "message": "History is open; close the TUI to talk again"})
            return
        if self.quitting:
            return
        self.assistant.prompt(text)

    def request_history(self):
        if self.quitting:
            return
        if self.history_mode:
            self.mascot.post_event({"type": "notice", "message": "History is already open"})
            return
        if self.assistant.busy:
            self.history_pending = True
            self.mascot.post_event({"type": "notice", "message": "I'll open history when this task finishes"})
            return
        self.open_history()

    def open_history(self):
        if self.history_mode:
            return
        self.history_mode = True
        self.mascot.post_event({"type": "notice", "message": "Opening history TUI…"})
        threading.Thread(target=self._history_worker, name="pi-desktop-history", daemon=True).start()

    def _history_worker(self):
        proc = None
        try:
            self.assistant.stop(timeout=10)
            SESSION_DIR.mkdir(parents=True, exist_ok=True)
            # One history state folder per bot session so two bots can open
            # their history TUIs without colliding on done/started/pid files.
            state = DATA_DIR / "history" / self.session_id
            state.mkdir(parents=True, exist_ok=True)
            done = state / "done.txt"
            started = state / "started.txt"
            pidfile = state / "pid.txt"
            for path in (done, started, pidfile):
                try:
                    path.unlink()
                except FileNotFoundError:
                    pass
            python_exe = Path(sys.executable).with_name("python.exe")
            if not python_exe.exists():
                python_exe = Path(sys.executable)
            args = [str(python_exe), str(APP_DIR / "desktop.py"), "--history-runner",
                    str(done), str(started), str(pidfile), self.session_id]
            launched_via_wt = False
            wt = shutil.which("wt.exe")
            if not wt:
                candidate = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WindowsApps" / "wt.exe"
                if candidate.exists():
                    wt = str(candidate)
            if wt:
                try:
                    subprocess.run(
                        [wt, "-w", "0", "new-tab", "--title", "Pi Desktop History",
                         "--suppressApplicationTitle", *args],
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                        timeout=10,
                    )
                    deadline = time.monotonic() + 5
                    while time.monotonic() < deadline and not started.exists() and not done.exists():
                        time.sleep(0.1)
                    launched_via_wt = started.exists() or done.exists()
                except Exception as exc:
                    log_line(f"history-wt-error {type(exc).__name__}: {exc}")
            WORKSPACE_DIR.mkdir(parents=True, exist_ok=True)
            if not launched_via_wt:
                proc = subprocess.Popen(
                    args,
                    cwd=str(WORKSPACE_DIR),
                    creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0),
                )
                log_line(f"history-fallback-started pid={proc.pid}")
            else:
                log_line("history-wt-tab-started")
            code = 0
            while True:
                if done.exists():
                    try:
                        code = int(done.read_text(encoding="utf-8").strip())
                    except Exception:
                        code = 0
                    break
                if proc is not None:
                    if proc.poll() is not None:
                        code = proc.returncode or 0
                        break
                elif pidfile.exists():
                    try:
                        pid = int(pidfile.read_text(encoding="utf-8").strip())
                    except Exception:
                        pid = 0
                    if pid and not _pid_alive(pid):
                        time.sleep(0.15)
                        if done.exists():
                            continue
                        break
                time.sleep(0.25)
            log_line(f"history-tui-closed code={code}")
            if code:
                self.events.put(("history_error", f"TUI exit code {code}"))
                return
        except Exception as exc:
            self.events.put(("history_error", type(exc).__name__))
            return
        self.events.put(("history_closed", 0))

    def _on_history_closed(self):
        self.history_mode = False
        self.mascot.post_event({"type": "notice", "message": "History closed — starting assistant"})
        self.root.after(150, self._start_assistant)

    def _on_duplicate(self):
        try:
            proc = _launch_new_bot()
            log_line(f"duplicate-launched pid={proc.pid}")
            return True
        except Exception as exc:
            log_line(f"duplicate-launch-error {type(exc).__name__}: {exc}")
            return False

    def _on_restart(self):
        slot = self.coordinator.slot
        was_active = bool(self.coordinator.active)
        # Release our slot first so the replacement can claim the exact same spot.
        try:
            self.coordinator.unregister()
        except Exception:
            pass
        try:
            proc = _launch_new_bot(existing_slot=slot)
            log_line(f"restart-launched pid={proc.pid} slot={slot}")
            return True
        except Exception as exc:
            log_line(f"restart-launch-error {type(exc).__name__}: {exc}")
            try:
                self.coordinator.register()
                if was_active:
                    self.coordinator.claim_active()
            except Exception:
                pass
            return False

    def _on_quit(self, fast: bool = False):
        if self.quitting:
            return
        self.quitting = True
        self.history_pending = False
        try:
            if fast:
                self.assistant.kill()
            else:
                self.assistant.stop(abort=True, timeout=3)
        except Exception:
            pass
        log_line("desktop quit fast" if fast else "desktop quit")


def main():
    if os.name != "nt":
        raise SystemExit("Pi Desktop currently targets Windows")
    parser = argparse.ArgumentParser(description="Pi Desktop companion")
    parser.add_argument("--setup", action="store_true", help="reopen the first-run setup wizard")
    args = parser.parse_args()
    try:
        root = tk.Tk()
        if args.setup or not load_settings()["model"]:
            if not run_setup(root):
                root.destroy()
                return
        DesktopApp(root)
        root.mainloop()
    except Exception as exc:
        log_line(f"desktop-fatal {type(exc).__name__}: {exc}")
        raise
