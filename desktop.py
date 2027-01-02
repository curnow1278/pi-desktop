"""Stable Windows entry point for Pi Desktop and its history subprocess."""

import sys


def main():
    if sys.argv[1:2] == ["--history-runner"]:
        from pi_desktop.features.history.runner import main as run_history

        return run_history(sys.argv[2:])

    from pi_desktop.kernel.app import main as run_desktop

    return run_desktop()


if __name__ == "__main__":
    raise SystemExit(main())
