"""Local-only Pi Desktop profile, Pi CLI wiring, and router registration."""
from __future__ import annotations

import ipaddress
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unicodedata
from urllib.parse import urlsplit

APP_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "PiDesktopCompanion"
AGENT_DIR = DATA_DIR / "agent"
WORKSPACE_DIR = DATA_DIR / "workspace"
SETTINGS_PATH = AGENT_DIR / "desktop-profile.json"
MODELS_PATH = AGENT_DIR / "models.json"
DEFAULTS = {"address_as": "", "provider": "", "model": "", "thinking": "low"}
THINKING = {"off", "minimal", "low", "medium", "high", "xhigh", "max"}
PROVIDER_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
MODEL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,199}")
ROUTER_APIS = ("openai-completions", "openai-responses", "anthropic-messages")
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


def read_object(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    if not isinstance(value, dict):
        raise ValueError(f"Expected a JSON object in {path.name}.")
    return value


def write_object(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as tmp:
            tmp_path = Path(tmp.name)
            json.dump(value, tmp, indent=2, ensure_ascii=False)
            tmp.write("\n")
        tmp_path.replace(path)
    finally:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)


def address_name(value: str) -> str:
    value = value.strip()
    if len(value) > 80 or any(unicodedata.category(c) in {"Cc", "Cs", "Zl", "Zp"} for c in value):
        raise ValueError("Use a single-line name or nickname of at most 80 characters.")
    return value


def model_pair(provider: str, model: str) -> tuple[str, str]:
    if not PROVIDER_ID.fullmatch(provider) or not MODEL_ID.fullmatch(model):
        raise ValueError("Invalid provider or model ID.")
    return provider, model


def load_settings() -> dict[str, str]:
    try:
        raw = read_object(SETTINGS_PATH)
        prefs = {key: raw.get(key, default) for key, default in DEFAULTS.items()}
        if any(not isinstance(value, str) for value in prefs.values()):
            raise ValueError("Invalid preferences.")
        model_pair(prefs["provider"], prefs["model"])
        prefs["address_as"] = address_name(prefs["address_as"])
        if prefs["thinking"] not in THINKING:
            prefs["thinking"] = DEFAULTS["thinking"]
        return prefs
    except (OSError, ValueError):
        return dict(DEFAULTS)


def save_profile(address_as: str, provider: str, model: str, thinking: str = "low") -> None:
    model_pair(provider, model)
    if thinking not in THINKING:
        raise ValueError("Invalid thinking level.")
    write_object(SETTINGS_PATH, {"address_as": address_name(address_as), "provider": provider,
                                 "model": model, "thinking": thinking})


def router_url(value: str) -> str:
    value = value.strip()
    if not value or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in value) or any(c in value for c in "\\?#"):
        raise ValueError("Enter a base URL without query parameters or fragments.")
    url = urlsplit(value)
    if not url.hostname or "@" in url.netloc or url.port == 0:
        raise ValueError("Enter a base URL without embedded credentials.")
    is_loopback = url.hostname == "localhost"
    try:
        is_loopback = is_loopback or ipaddress.ip_address(url.hostname).is_loopback
    except ValueError:
        pass
    if url.scheme != "https" and not (url.scheme == "http" and is_loopback):
        raise ValueError("Use HTTPS for routers. HTTP is allowed only on loopback.")
    return value.rstrip("/")


def add_router(alias: str, base_url: str, api: str, model: str) -> str:
    alias, model = alias.strip().lower(), model.strip()
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,35}", alias):
        raise ValueError("Use a router label with 1–36 letters, numbers, or hyphens.")
    provider = "desktop-router-" + alias
    model_pair(provider, model)
    base_url = router_url(base_url)
    if api not in ROUTER_APIS:
        raise ValueError("Choose a supported router API.")
    config = read_object(MODELS_PATH)
    providers = config.setdefault("providers", {})
    if not isinstance(providers, dict):
        raise ValueError("The local models.json has an invalid providers section.")
    if provider in providers:
        router = providers[provider]
        if (not isinstance(router, dict) or router.get("baseUrl") != base_url or router.get("api") != api
                or not isinstance(router.get("models"), list)):
            raise ValueError("This label already exists. Use a new label for a different endpoint or protocol.")
    else:
        router = providers[provider] = {"baseUrl": base_url, "api": api, "models": []}
    if not any(isinstance(item, dict) and item.get("id") == model for item in router["models"]):
        router["models"].append({"id": model, "input": ["text"]})
        write_object(MODELS_PATH, config)
    return provider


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
