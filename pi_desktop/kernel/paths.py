"""Source paths and storage roots for the development edition."""

import os
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parents[1]
APP_DIR = PACKAGE_DIR.parent
DATA_DIR = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "PiDesktop"
SESSION_DIR = DATA_DIR / "sessions"
WORKSPACE_DIR = DATA_DIR / "workspace"
APP_SKILLS_DIR = APP_DIR / "skills"
DESKTOP_EXTENSION = PACKAGE_DIR / "integrations" / "pi" / "desktop_tools.ts"
