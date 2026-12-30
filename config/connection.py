from __future__ import annotations

import sqlite3
from pathlib import Path

from config.settings import settings


def get_database_path() -> Path:
    settings.ensure_directories()
    return settings.database_path


def get_connection() -> sqlite3.Connection:
    db_path = get_database_path()
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def test_connection() -> bool:
    try:
        with get_connection() as conn:
            conn.execute("SELECT 1;")
        return True
    except sqlite3.Error:
        return False
