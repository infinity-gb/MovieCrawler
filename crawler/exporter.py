from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from config.settings import PROJECT_ROOT
from database.manager import get_all_movies_with_links
from utils.logger import get_logger

logger = get_logger("crawler.exporter")


def export_to_json(output_path: str | Path | None = None) -> Path:
    """Export all movies and download links from SQLite to a structured JSON file."""
    if output_path is None:
        path = PROJECT_ROOT / "data" / "export.json"
    else:
        path = Path(output_path)
        if not path.is_absolute():
            path = PROJECT_ROOT / path

    path.parent.mkdir(parents=True, exist_ok=True)

    movies = get_all_movies_with_links()
    payload = {
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "total_movies": len(movies),
        "total_links": sum(len(m.get("links", [])) for m in movies),
        "movies": movies,
    }

    path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    logger.info("Exported %d movie(s) and %d link(s) to %s",
                payload["total_movies"], payload["total_links"], path)
    return path
