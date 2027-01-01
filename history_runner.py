"""Run the dedicated Pi TUI in a console/tab and signal when it exits."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys

from assistant import tui_command
from desktop_profile import WORKSPACE_DIR, available_models, desktop_env, load_settings


def main() -> int:
    if len(sys.argv) != 5:
        return 2
    done = Path(sys.argv[1])
    started = Path(sys.argv[2])
    pidfile = Path(sys.argv[3])
    session_id = sys.argv[4]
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


if __name__ == "__main__":
    raise SystemExit(main())
