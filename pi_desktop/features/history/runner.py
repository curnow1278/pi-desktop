"""Run the dedicated Pi TUI in a console/tab and signal when it exits."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess

from pi_desktop.features.setup.profile import load_settings
from pi_desktop.integrations.pi.cli import available_models, desktop_env
from pi_desktop.integrations.pi.rpc import tui_command
from pi_desktop.paths import WORKSPACE_DIR


def main(args: list[str]) -> int:
    if len(args) != 4:
        return 2
    done, started, pidfile = map(Path, args[:3])
    session_id = args[3]
    started.write_text(str(os.getpid()), encoding="utf-8")
    pidfile.write_text(str(os.getpid()), encoding="utf-8")
    code = 1
    try:
        prefs = load_settings()
        if (prefs["provider"], prefs["model"]) not in available_models():
            return 1
        proc = subprocess.Popen(tui_command(session_id, prefs), cwd=str(WORKSPACE_DIR), env=desktop_env())
        code = proc.wait()
    except Exception:
        code = 1
    finally:
        try:
            done.write_text(str(code), encoding="utf-8")
        except Exception:
            pass
    return 0
