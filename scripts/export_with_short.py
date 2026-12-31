#!/usr/bin/env python3
import argparse
import json
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from config.connection import get_connection


def ensure_short_column():
    with get_connection() as conn:
        try:
            conn.execute("ALTER TABLE download_links ADD COLUMN short_url TEXT")
        except sqlite3.OperationalError:
            pass
        conn.commit()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--output", default=str(ROOT / "data" / "export.json"))
    args = ap.parse_args()

    out = Path(args.output)
    if not out.is_absolute():
        out = ROOT / out
    out.parent.mkdir(parents=True, exist_ok=True)

    ensure_short_column()

    with get_connection() as conn:
        movies = conn.execute("SELECT * FROM movies ORDER BY id").fetchall()
        payload_movies = []
        total_links = 0
        for m in movies:
            md = dict(m)
            rows = conn.execute(
                "SELECT episode, season, quality, language, file_name, file_size, "
                "driveseed_url, short_url, resolved_at "
                "FROM download_links WHERE movie_id = ? ORDER BY season, episode, quality",
                (m["id"],),
            ).fetchall()
            links = [dict(r) for r in rows]
            md["links"] = links
            total_links += len(links)
            payload_movies.append(md)

    payload = {
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "total_movies": len(payload_movies),
        "total_links": total_links,
        "movies": payload_movies,
    }
    out.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    print("Exported %d movies, %d links -> %s" % (len(payload_movies), total_links, out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
