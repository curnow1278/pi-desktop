"""Run the dedicated Pi TUI in a console/tab and signal when it exits."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys

from pi_desktop.integrations.pi.rpc import desktop_env, tui_command
from pi_desktop.kernel.paths import WORKSPACE_DIR


def main(args: list[str]) -> int:
    if len(args) != 4:
        return 2
    done, started, pidfile = map(Path, args[:3])
    session_id = args[3]
    started.write_text(str(os.getpid()), encoding="utf-8")
    pidfile.write_text(str(os.getpid()), encoding="utf-8")
    code = 1
    try:
        env = desktop_env()
        proc = subprocess.Popen(tui_command(session_id), cwd=str(WORKSPACE_DIR), env=env)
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
    raise SystemExit(main(sys.argv[1:]))
