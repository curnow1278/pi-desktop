"""Install root and per-user storage, independent of the current directory."""
import os
from pathlib import Path

APP_DIR = Path(__file__).resolve().parents[1]
DATA_DIR = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "PiDesktopCompanion"
AGENT_DIR = DATA_DIR / "agent"
WORKSPACE_DIR = DATA_DIR / "workspace"
