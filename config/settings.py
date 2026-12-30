from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env")


def _get_bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _get_int(name: str, default: int) -> int:
    value = os.getenv(name)
    if value is None:
        return default
    try:
        return int(value)
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer, got {value!r}") from exc


def _get_float(name: str, default: float) -> float:
    value = os.getenv(name)
    if value is None:
        return default
    try:
        return float(value)
    except ValueError as exc:
        raise ValueError(f"{name} must be a float, got {value!r}") from exc


@dataclass(frozen=True)
class Settings:
    app_env: str
    log_level: str
    database_path: Path
    headless: bool
    playwright_timeout_ms: int
    crawl_delay_seconds: float
    max_crawl_depth: int
    logs_dir: Path
    proxy_url: str | None
    proxies_file: str | None
    stealth: bool

    @classmethod
    def from_env(cls) -> "Settings":
        db_raw = os.getenv("DATABASE_PATH", "database/moviecrawler.db")
        db_path = Path(db_raw)
        if not db_path.is_absolute():
            db_path = PROJECT_ROOT / db_path
        return cls(
            app_env=os.getenv("APP_ENV", "development"),
            log_level=os.getenv("LOG_LEVEL", "INFO").upper(),
            database_path=db_path,
            headless=_get_bool("HEADLESS", True),
            playwright_timeout_ms=_get_int("PLAYWRIGHT_TIMEOUT_MS", 30000),
            crawl_delay_seconds=_get_float("CRAWL_DELAY_SECONDS", 1.0),
            max_crawl_depth=_get_int("MAX_CRAWL_DEPTH", 3),
            logs_dir=PROJECT_ROOT / "logs",
            proxy_url=os.getenv("PROXY_URL"),
            proxies_file=os.getenv("PROXIES_FILE"),
            stealth=_get_bool("STEALTH", True),
        )

    def ensure_directories(self) -> None:
        self.logs_dir.mkdir(parents=True, exist_ok=True)
        self.database_path.parent.mkdir(parents=True, exist_ok=True)


settings = Settings.from_env()
