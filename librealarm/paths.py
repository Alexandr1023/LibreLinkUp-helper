from __future__ import annotations

import os
from pathlib import Path


def get_app_dir() -> Path:
    """Return a per-user data directory, outside the source checkout."""
    base = os.environ.get("LOCALAPPDATA")
    if not base:
        base = str(Path.home() / "AppData" / "Local")
    app_dir = Path(base) / "LibreAlarm"
    app_dir.mkdir(parents=True, exist_ok=True)
    return app_dir


APP_DIR = get_app_dir()
SETTINGS_PATH = APP_DIR / "settings.json"
DATABASE_PATH = APP_DIR / "readings.sqlite3"
