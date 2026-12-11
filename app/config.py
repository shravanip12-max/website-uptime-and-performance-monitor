"""Application configuration and environment defaults."""

from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DASHBOARD_DIR = BASE_DIR / "dashboard"
DATA_DIR = BASE_DIR / "data"


def get_db_path() -> Path:
    """Return the configured SQLite database path."""
    env_path = os.getenv("MONITOR_DB_PATH")
    if env_path:
        return Path(env_path)
    return DATA_DIR / "monitor.db"


HOST = os.getenv("MONITOR_HOST", "127.0.0.1")
PORT = int(os.getenv("PORT", os.getenv("MONITOR_PORT", "8000")))
DEFAULT_RETENTION_DAYS = int(os.getenv("MONITOR_RETENTION_DAYS", "30"))
MAX_CONCURRENT_CHECKS = int(os.getenv("MONITOR_MAX_CONCURRENT", "15"))
AUTO_SEED_DEMO = os.getenv("AUTO_SEED_DEMO", "0") == "1"
USER_AGENT = "PulseWatch-Monitor/1.0 (+https://localhost)"
