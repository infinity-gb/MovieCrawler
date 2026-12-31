#!/usr/bin/env python3
import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from config.connection import get_connection


def find_movies(conn, movie_id=None, title=None, source_url=None):
    q = ("SELECT id, title, content_type, source_url, "
         "(SELECT COUNT(*) FROM download_links WHERE movie_id = movies.id) AS link_count "
         "FROM movies WHERE 1=1")
    params = []
    if movie_id is not None:
        q += " AND id = ?"
        params.append(movie_id)
    if title:
        q += " AND LOWER(title) LIKE LOWER(?)"
        params.append(f"%{title}%")
    if source_url:
        q += " AND source_url = ?"
        params.append(source_url)
    return [dict(r) for r in conn.execute(q, params).fetchall()]


def find_links(conn, driveseed_url=None, movie_id=None):
    q = ("SELECT dl.id, dl.movie_id, dl.season, dl.episode, dl.quality, "
         "dl.driveseed_url, dl.short_url, m.title "
         "FROM download_links dl JOIN movies m ON m.id = dl.movie_id WHERE 1=1")
    params = []
    if driveseed_url:
        q += " AND dl.driveseed_url = ?"
        params.append(driveseed_url)
    if movie_id is not None:
        q += " AND dl.movie_id = ?"
        params.append(movie_id)
    return [dict(r) for r in conn.execute(q, params).fetchall()]


def main():
    ap = argparse.ArgumentParser(description="Delete bad data from MovieCrawler DB")
    ap.add_argument("--movie-id", type=int)
    ap.add_argument("--title", help="case-insensitive substring on movie title")
    ap.add_argument("--source-url", help="exact source_url of movie/series page")
    ap.add_argument("--driveseed-url", help="delete a single link by driveseed URL")
    ap.add_argument("--reset-task", action="store_true",
                    help="set crawl_tasks for these source URLs back to PENDING")
    ap.add_argument("--delete-task", action="store_true",
                    help="delete crawl_tasks rows for these source URLs")
    ap.add_argument("--list", action="store_true", help="dry-run: only list matches")
    ap.add_argument("--yes", "-y", action="store_true", help="skip confirmation")
    args = ap.parse_args()

    if not any([args.movie_id is not None, args.title, args.source_url, args.driveseed_url]):
        ap.error("provide at least one of --movie-id, --title, --source-url, --driveseed-url")

    with get_connection() as conn:
        # Single link deletion
        if args.driveseed_url:
            links = find_links(conn, driveseed_url=args.driveseed_url)
            if not links:
                print("No matching link found.")
                return 0
            for l in links:
                print(f"LINK id={l['id']} movie={l['movie_id']} '{l['title'][:60]}' "
                      f"S{l['season']} {l['episode']} {l['quality']} -> {l['driveseed_url']}")
            if args.list:
                return 0
            if not args.yes:
                if input(f"Delete {len(links)} link(s)? [y/N] ").strip().lower() != "y":
                    print("Cancelled.")
                    return 0
            conn.execute("DELETE FROM download_links WHERE driveseed_url = ?",
                         (args.driveseed_url,))
            conn.commit()
            print(f"Deleted {len(links)} link(s).")
            return 0

        # Movie(s) deletion
        movies = find_movies(conn, movie_id=args.movie_id,
                             title=args.title, source_url=args.source_url)
        if not movies:
            print("No matching movies found.")
            return 0

        print(f"Found {len(movies)} movie(s):")
        for m in movies:
            print(f"  id={m['id']} type={m['content_type']} links={m['link_count']} "
                  f"title={m['title'][:80]}")
            print(f"      source_url={m['source_url']}")

        if args.list:
            return 0
        if not args.yes:
            if input(f"Delete these {len(movies)} movie(s) + links? [y/N] ").strip().lower() != "y":
                print("Cancelled.")
                return 0

        for m in movies:
            conn.execute("DELETE FROM movies WHERE id = ?", (m["id"],))
        conn.commit()
        print(f"Deleted {len(movies)} movie(s) (their links cascade-deleted).")

        if args.reset_task or args.delete_task:
            for m in movies:
                su = m["source_url"]
                if args.delete_task:
                    conn.execute("DELETE FROM crawl_tasks WHERE url = ?", (su,))
                elif args.reset_task:
                    conn.execute(
                        "UPDATE crawl_tasks SET status='PENDING', last_error=NULL, "
                        "updated_at=CURRENT_TIMESTAMP WHERE url = ?",
                        (su,),
                    )
            conn.commit()
            print(f"Updated crawl_tasks for {len(movies)} source URL(s).")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
