"""Launch Pi in the dedicated Desktop profile and query its local catalog."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess

from pi_desktop.paths import AGENT_DIR, WORKSPACE_DIR
from pi_desktop.features.setup.profile import PROVIDER_ID, model_pair

ISOLATED_FLAGS = ("--no-approve", "--no-extensions", "--no-mcp", "--no-skills",
                  "--no-prompt-templates", "--no-themes", "--no-context-files", "--offline")
OS_ENV = {"SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "COMSPEC", "PATH", "PATHEXT", "TEMP", "TMP",
          "USERPROFILE", "HOMEDRIVE", "HOMEPATH", "APPDATA", "LOCALAPPDATA", "PROGRAMFILES",
          "PROGRAMFILES(X86)", "PROGRAMDATA", "COMMONPROGRAMFILES", "OS", "NUMBER_OF_PROCESSORS"}


def desktop_env() -> dict[str, str]:
    # Bring along Windows runtime paths, not the parent Pi profile, provider keys,
    # endpoint overrides, or NODE_OPTIONS. Pi is the credential store.
    return {**{k: v for k, v in os.environ.items() if k.upper() in OS_ENV},
            "PI_CODING_AGENT_DIR": str(AGENT_DIR)}


def pi_command() -> list[str]:
    node = shutil.which("node")
    if not node:
        candidate = Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "nodejs" / "node.exe"
        node = str(candidate) if candidate.is_file() else None
    if not node:
        raise FileNotFoundError("Node.js was not found. Install Node.js 22.19+ and restart setup.")
    suffix = Path("node_modules/@earendil-works/pi-coding-agent/dist/bundle/cli.js")
    roots = [Path(p).parent for p in (shutil.which("pi.cmd"), shutil.which("pi")) if p]
    if os.environ.get("APPDATA"):
        roots.append(Path(os.environ["APPDATA"]) / "npm")
    for root in roots:
        if (root / suffix).is_file():
            return [node, str(root / suffix)]
    raise FileNotFoundError("Pi was not found. Run npm install -g @earendil-works/pi-coding-agent@1.12.0.")


def prepare_dirs() -> None:
    AGENT_DIR.mkdir(parents=True, exist_ok=True)
    WORKSPACE_DIR.mkdir(parents=True, exist_ok=True)


def auth_command(provider: str, api_key: bool = False) -> list[str]:
    if not PROVIDER_ID.fullmatch(provider):
        raise ValueError("Enter a Pi provider ID (lowercase letters, numbers, dashes or underscores).")
    return pi_command() + ["auth", "login", provider] + (["--api-key"] if api_key else [])


def available_models() -> list[tuple[str, str]]:
    """Ask Pi for configured models. Never send a model prompt or load an extension."""
    prepare_dirs()
    command = pi_command() + ["--mode", "rpc", "--no-session", *ISOLATED_FLAGS]
    request = json.dumps({"id": "setup-models", "type": "get_available_models"}) + "\n"
    result = subprocess.run(command, input=request.encode(), capture_output=True, timeout=25,
                            cwd=WORKSPACE_DIR, env=desktop_env(),
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    for line in result.stdout.splitlines():
        try:
            record = json.loads(line)
        except (ValueError, UnicodeError):
            continue
        if not isinstance(record, dict) or record.get("id") != "setup-models" or record.get("success") is not True:
            continue
        pairs = set()
        for item in record["data"]["models"]:
            provider, model = item.get("provider"), item.get("id")
            if isinstance(provider, str) and isinstance(model, str):
                try:
                    pairs.add(model_pair(provider, model))
                except ValueError:
                    continue
        return sorted(pairs)
    raise RuntimeError("Pi couldn't list models. Check that Pi 1.12.0 or a compatible version is installed.")
