from __future__ import annotations

import hashlib
import sqlite3
from urllib.parse import urlparse

from config.connection import get_connection
from utils.logger import get_logger

logger = get_logger("database.manager")

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS movies (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    movie_key TEXT NOT NULL UNIQUE,
    title TEXT,
    source_url TEXT NOT NULL,
    content_type TEXT DEFAULT 'movie',
    total_seasons INTEGER,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS download_links (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    movie_id INTEGER NOT NULL REFERENCES movies(id) ON DELETE CASCADE,
    episode TEXT,
    season INTEGER,
    quality TEXT,
    language TEXT,
    file_name TEXT,
    file_size TEXT,
    driveseed_url TEXT NOT NULL UNIQUE,
    resolved_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS crawl_tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    url TEXT NOT NULL UNIQUE,
    task_type TEXT DEFAULT 'auto',
    status TEXT NOT NULL DEFAULT 'PENDING',
    attempts INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    updated_at TEXT DEFAULT CURRENT_TIMESTAMP
);
"""

TASK_STATUSES = ("PENDING", "RUNNING", "COMPLETED", "FAILED")


def init_db() -> None:
    with get_connection() as conn:
        conn.executescript(SCHEMA_SQL)
        migrations = [
            ("download_links", "episode TEXT"),
            ("download_links", "season INTEGER"),
            ("download_links", "short_url TEXT"),
            ("movies", "total_seasons INTEGER"),
            ("movies", "content_type TEXT DEFAULT 'movie'"),
            ("crawl_tasks", "task_type TEXT DEFAULT 'auto'"),
        ]
        for table, coldef in migrations:
            try:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {coldef}")
            except sqlite3.OperationalError:
                pass
        conn.commit()
    logger.info("Database initialized")


def _canonical_movie_key(source_url: str) -> str:
    p = urlparse(source_url.strip().lower())
    clean = f"{p.netloc}{p.path}".rstrip("/")
    return hashlib.sha1(clean.encode("utf-8")).hexdigest()


# ------------------------------------------------------------
# Movies & links
# ------------------------------------------------------------
def movie_exists(source_url: str) -> bool:
    key = _canonical_movie_key(source_url)
    with get_connection() as conn:
        row = conn.execute(
            "SELECT 1 FROM movies WHERE movie_key = ?", (key,)
        ).fetchone()
    return row is not None


def upsert_movie(
    source_url: str,
    title: str | None,
    is_series: bool | None = None,
    total_seasons: int | None = None,
) -> int:
    key = _canonical_movie_key(source_url)
    content_type = None
    if is_series is not None:
        content_type = "series" if is_series else "movie"
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO movies (movie_key, title, source_url, content_type, total_seasons, updated_at)
            VALUES (?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(movie_key) DO UPDATE SET
                title = excluded.title,
                content_type = COALESCE(excluded.content_type, movies.content_type),
                total_seasons = COALESCE(excluded.total_seasons, movies.total_seasons),
                updated_at = CURRENT_TIMESTAMP
            """,
            (key, title or "", source_url, content_type, total_seasons),
        )
        row = conn.execute(
            "SELECT id FROM movies WHERE movie_key = ?", (key,)
        ).fetchone()
        conn.commit()
        return int(row["id"])


def insert_download_link(
    movie_id: int,
    driveseed_url: str,
    quality: str | None,
    language: str | None,
    file_name: str | None,
    file_size: str | None,
    episode: str | None = None,
    season: int | None = None,
) -> None:
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO download_links
                (movie_id, episode, season, quality, language, file_name, file_size, driveseed_url)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(driveseed_url) DO UPDATE SET
                episode = excluded.episode,
                season = excluded.season,
                quality = excluded.quality,
                language = excluded.language,
                file_name = excluded.file_name,
                file_size = excluded.file_size,
                resolved_at = CURRENT_TIMESTAMP
            """,
            (movie_id, episode, season, quality, language, file_name, file_size, driveseed_url),
        )
        conn.commit()


def get_movie_with_links(source_url: str) -> dict | None:
    key = _canonical_movie_key(source_url)
    with get_connection() as conn:
        m = conn.execute(
            "SELECT * FROM movies WHERE movie_key = ?", (key,)
        ).fetchone()
        if not m:
            return None
        links = conn.execute(
            "SELECT episode, season, quality, language, file_name, file_size, driveseed_url, short_url "
            "FROM download_links WHERE movie_id = ? ORDER BY season, episode",
            (m["id"],),
        ).fetchall()
    return {
        "movie": dict(m),
        "links": [dict(l) for l in links],
    }


def get_quality_count(movie_id: int) -> int:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT COUNT(DISTINCT quality) AS c FROM download_links WHERE movie_id = ?",
            (movie_id,),
        ).fetchone()
    return int(row["c"]) if row and row["c"] is not None else 0


def get_stored_seasons(movie_id: int) -> list[int]:
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT DISTINCT season FROM download_links "
            "WHERE movie_id = ? AND season IS NOT NULL ORDER BY season",
            (movie_id,),
        ).fetchall()
    return [int(r["season"]) for r in rows if r["season"] is not None]


def get_episode_counts_by_season(movie_id: int) -> dict[int, int]:
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT season, COUNT(DISTINCT episode) AS c
            FROM download_links
            WHERE movie_id = ? AND season IS NOT NULL AND episode IS NOT NULL
            GROUP BY season
            ORDER BY season
            """,
            (movie_id,),
        ).fetchall()
    return {int(r["season"]): int(r["c"]) for r in rows if r["season"] is not None}


def get_all_movies_with_links() -> list[dict]:
    with get_connection() as conn:
        movies = conn.execute(
            "SELECT * FROM movies ORDER BY id"
        ).fetchall()
        result = []
        for m in movies:
            links = conn.execute(
                "SELECT episode, season, quality, language, file_name, file_size, driveseed_url, short_url, resolved_at "
                "FROM download_links WHERE movie_id = ? ORDER BY season, episode, quality",
                (m["id"],),
            ).fetchall()
            m_dict = dict(m)
            m_dict["links"] = [dict(l) for l in links]
            result.append(m_dict)
    return result


# ------------------------------------------------------------
# Crawl task management
# ------------------------------------------------------------
def add_task(url: str, task_type: str = "auto") -> int:
    url = url.strip()
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO crawl_tasks (url, task_type, status, attempts, last_error, updated_at)
            VALUES (?, ?, 'PENDING', 0, NULL, CURRENT_TIMESTAMP)
            ON CONFLICT(url) DO UPDATE SET
                task_type = excluded.task_type,
                status = 'PENDING',
                last_error = NULL,
                updated_at = CURRENT_TIMESTAMP
            """,
            (url, task_type),
        )
        row = conn.execute(
            "SELECT id FROM crawl_tasks WHERE url = ?", (url,)
        ).fetchone()
        conn.commit()
        return int(row["id"])


def get_tasks(status: str | None = None) -> list[dict]:
    with get_connection() as conn:
        if status:
            rows = conn.execute(
                "SELECT * FROM crawl_tasks WHERE UPPER(status) = UPPER(?) ORDER BY id",
                (status,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM crawl_tasks ORDER BY id"
            ).fetchall()
    return [dict(r) for r in rows]


def get_pending_tasks(limit: int = 10) -> list[dict]:
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM crawl_tasks WHERE status = 'PENDING' ORDER BY id LIMIT ?",
            (limit,),
        ).fetchall()
    return [dict(r) for r in rows]


def get_next_pending_task() -> dict | None:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM crawl_tasks WHERE status = 'PENDING' ORDER BY id LIMIT 1"
        ).fetchone()
    return dict(row) if row else None


def mark_task_running(task_id: int) -> None:
    with get_connection() as conn:
        conn.execute(
            """
            UPDATE crawl_tasks
            SET status = 'RUNNING', attempts = attempts + 1, updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (task_id,),
        )
        conn.commit()


def mark_task_completed(task_id: int) -> None:
    with get_connection() as conn:
        conn.execute(
            "UPDATE crawl_tasks SET status = 'COMPLETED', last_error = NULL, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (task_id,),
        )
        conn.commit()


def mark_task_failed(task_id: int, error: str | None = None) -> None:
    err = (error or "").strip()[:1000]
    with get_connection() as conn:
        conn.execute(
            "UPDATE crawl_tasks SET status = 'FAILED', last_error = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (err, task_id),
        )
        conn.commit()


def reset_running_tasks() -> int:
    with get_connection() as conn:
        cur = conn.execute(
            """
            UPDATE crawl_tasks
            SET status = 'PENDING',
                last_error = 'Reset from RUNNING after interruption',
                updated_at = CURRENT_TIMESTAMP
            WHERE status = 'RUNNING'
            """
        )
        conn.commit()
    return cur.rowcount


def retry_failed_tasks() -> int:
    with get_connection() as conn:
        cur = conn.execute(
            """
            UPDATE crawl_tasks
            SET status = 'PENDING',
                last_error = NULL,
                updated_at = CURRENT_TIMESTAMP
            WHERE status = 'FAILED'
            """
        )
        conn.commit()
    return cur.rowcount


def get_status_summary() -> dict:
    with get_connection() as conn:
        task_counts = {}
        for st in TASK_STATUSES:
            row = conn.execute(
                "SELECT COUNT(*) AS c FROM crawl_tasks WHERE status = ?", (st,)
            ).fetchone()
            task_counts[st] = int(row["c"]) if row else 0

        total_tasks = sum(task_counts.values())

        movie_row = conn.execute("SELECT COUNT(*) AS c FROM movies").fetchone()
        series_row = conn.execute(
            "SELECT COUNT(*) AS c FROM movies WHERE content_type = 'series'"
        ).fetchone()
        link_row = conn.execute("SELECT COUNT(*) AS c FROM download_links").fetchone()

        return {
            "total_tasks": total_tasks,
            "tasks": task_counts,
            "total_movies": int(movie_row["c"]) if movie_row else 0,
            "total_series": int(series_row["c"]) if series_row else 0,
            "total_links": int(link_row["c"]) if link_row else 0,
        }

def update_short_url(driveseed_url: str, short_url: str | None) -> int:
    with get_connection() as conn:
        cur = conn.execute(
            "UPDATE download_links SET short_url = ? WHERE driveseed_url = ?",
            (short_url, driveseed_url),
        )
        conn.commit()
    return cur.rowcount


def get_links_without_short_url(limit: int | None = None) -> list[dict]:
    with get_connection() as conn:
        q = (
            "SELECT dl.id, dl.movie_id, dl.driveseed_url, dl.quality, dl.episode, dl.season, "
            "m.title AS movie_title "
            "FROM download_links dl JOIN movies m ON m.id = dl.movie_id "
            "WHERE dl.short_url IS NULL OR TRIM(dl.short_url) = '' "
            "ORDER BY dl.id"
        )
        if limit is not None:
            q += " LIMIT ?"
            rows = conn.execute(q, (limit,)).fetchall()
        else:
            rows = conn.execute(q).fetchall()
    return [dict(r) for r in rows]
