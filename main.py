from __future__ import annotations

import argparse
import sys

from config.connection import get_database_path, test_connection
from config.settings import settings
from crawler.coordinator import run_pending_tasks
from crawler.exporter import export_to_json
from crawler.url_shortener import shorten
from database.manager import (
    add_task,
    get_links_without_short_url,
    get_status_summary,
    get_tasks,
    init_db,
    retry_failed_tasks,
    update_short_url,
)
from utils.logger import get_logger


def cmd_init(args: argparse.Namespace) -> int:
    logger = get_logger("cli")
    logger.info("Database path: %s", get_database_path())
    if not test_connection():
        logger.error("SQLite connection check: FAILED")
        return 1
    init_db()
    print(f"Database initialized at {get_database_path()}")
    return 0


def cmd_add_task(args: argparse.Namespace) -> int:
    logger = get_logger("cli")
    init_db()
    task_id = add_task(args.url, task_type=args.type)
    logger.info("Added task id=%s url=%s type=%s", task_id, args.url, args.type)
    print(f"Added task id={task_id}: {args.url} (type={args.type}, status=PENDING)")
    return 0


def cmd_tasks(args: argparse.Namespace) -> int:
    init_db()
    tasks = get_tasks(status=args.status)
    if not tasks:
        print("No tasks found.")
        return 0
    print(f"{'ID':<5} {'STATUS':<10} {'ATT':<4} {'TYPE':<12} URL")
    print("-" * 90)
    for t in tasks:
        print(
            f"{t['id']:<5} {t['status']:<10} {t['attempts']:<4} "
            f"{(t.get('task_type') or 'auto'):<12} {t['url']}"
        )
        if t.get("last_error"):
            print(f"      error: {t['last_error'][:120]}")
    return 0


def cmd_crawl(args: argparse.Namespace) -> int:
    logger = get_logger("cli")
    logger.info("Starting CLI crawl (limit=%s category=%s)", args.limit, args.category)

    if not test_connection():
        logger.error("SQLite connection check: FAILED")
        return 1

    if args.url:
        init_db()
        task_id = add_task(args.url, task_type=args.type)
        logger.info("Enqueued manual URL task id=%s: %s", task_id, args.url)

    summary = run_pending_tasks(
        limit=args.limit,
        category=args.category,
        auto_discover=not args.no_auto_discover,
    )
    print(
        f"Crawl complete: processed={summary['processed']} "
        f"succeeded={summary['succeeded']} failed={summary['failed']}"
    )
    return 0 if summary["failed"] == 0 else 2


def cmd_retry(args: argparse.Namespace) -> int:
    logger = get_logger("cli")
    init_db()
    count = retry_failed_tasks()
    logger.info("Reset %d FAILED task(s) to PENDING", count)
    print(f"Reset {count} failed task(s) to PENDING.")
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    init_db()
    summary = get_status_summary()
    print("MovieCrawler Status")
    print("-------------------")
    print(f"Database: {get_database_path()}")
    print(f"Total tasks: {summary['total_tasks']}")
    for st in ("PENDING", "RUNNING", "COMPLETED", "FAILED"):
        print(f"  {st:<10}: {summary['tasks'][st]}")
    print(f"Movies stored: {summary['total_movies']} (series: {summary['total_series']})")
    print(f"Download links stored: {summary['total_links']}")
    return 0


def cmd_export(args: argparse.Namespace) -> int:
    logger = get_logger("cli")
    init_db()
    path = export_to_json(args.output)
    logger.info("Exported JSON to %s", path)
    print(f"Exported data to {path}")
    return 0


def cmd_shorten(args: argparse.Namespace) -> int:
    logger = get_logger("cli")
    result = shorten(
        args.url,
        provider=args.provider,
        alias=getattr(args, "alias", None),
        ad_type=getattr(args, "ad_type", None),
    )
    if result.ok:
        logger.info("Shortened: %s -> %s", result.original_url, result.short_url)
        print(f"[{result.provider}] {result.short_url}")
        return 0
    logger.warning("Shortening failed: %s", result.error)
    print(f"Shortening failed: {result.error}")
    print(f"Original URL: {result.original_url}")
    return 1


def cmd_shorten_links(args: argparse.Namespace) -> int:
    logger = get_logger("cli")
    init_db()
    links = get_links_without_short_url(limit=args.limit)
    if not links:
        print("No links need shortening.")
        return 0

    total = len(links)
    ok_count = 0
    fail_count = 0

    import hashlib
    import re as _re

    for i, link in enumerate(links, 1):
        driveseed = link["driveseed_url"]
        alias = None
        if args.alias_prefix:
            h = hashlib.sha1(driveseed.encode("utf-8")).hexdigest()[:6]
            base = _re.sub(r"[^A-Za-z0-9]", "", link.get("movie_title") or "link")[:18].lower()
            alias = f"{args.alias_prefix}{base or 'x'}{h}"

        res = shorten(
            driveseed,
            provider=args.provider,
            alias=alias,
            ad_type=args.ad_type,
        )
        if res.ok and res.short_url:
            update_short_url(driveseed, res.short_url)
            ok_count += 1
            logger.info("[%d/%d] %s -> %s", i, total, driveseed[:80], res.short_url)
        else:
            fail_count += 1
            logger.warning("[%d/%d] FAILED %s: %s", i, total, driveseed[:80], res.error)

    print(f"Shortened {ok_count}/{total} link(s); failed={fail_count}")
    return 0 if fail_count == 0 else 2


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="moviecrawler",
        description="MovieCrawler CLI - movie/series crawler with Playwright + SQLite",
    )
    sub = parser.add_subparsers(dest="command")

    p_init = sub.add_parser("init", help="Initialize the project database")
    p_init.set_defaults(func=cmd_init)

    p_add = sub.add_parser("add-task", help="Add a crawling task")
    p_add.add_argument("url", help="URL to crawl (movie page, archive link, or modlist category)")
    p_add.add_argument(
        "--type",
        default="auto",
        choices=["auto", "movie_page", "archive", "discover"],
        help="Task type (default: auto)",
    )
    p_add.set_defaults(func=cmd_add_task)

    p_tasks = sub.add_parser("tasks", help="Display stored tasks")
    p_tasks.add_argument("--status", choices=["PENDING", "RUNNING", "COMPLETED", "FAILED"], default=None)
    p_tasks.set_defaults(func=cmd_tasks)

    p_crawl = sub.add_parser("crawl", help="Start crawling pending tasks")
    p_crawl.add_argument("--limit", type=int, default=None, help="Max number of tasks to process")
    p_crawl.add_argument("--category", choices=["bollywood", "hollywood"], default=None)
    p_crawl.add_argument("--url", default=None, help="Add and crawl this URL immediately")
    p_crawl.add_argument("--type", default="auto", choices=["auto", "movie_page", "archive", "discover"])
    p_crawl.add_argument("--no-auto-discover", action="store_true", help="Do not enqueue modlist discovery if no pending tasks")
    p_crawl.set_defaults(func=cmd_crawl)

    p_retry = sub.add_parser("retry", help="Retry failed tasks")
    p_retry.set_defaults(func=cmd_retry)

    p_status = sub.add_parser("status", help="Display crawler status")
    p_status.set_defaults(func=cmd_status)

    p_export = sub.add_parser("export", help="Export collected data to JSON")
    p_export.add_argument("--output", default=None, help="Output JSON path (default: data/export.json)")
    p_export.set_defaults(func=cmd_export)

    p_short = sub.add_parser("shorten", help="Shorten a URL via ShrinkEarn/ShrtFly")
    p_short.add_argument("url", help="URL to shorten")
    p_short.add_argument("--provider", choices=["auto", "shrinkearn", "shrtfly"], default="auto")
    p_short.add_argument("--alias", default=None, help="Optional custom alias")
    p_short.add_argument("--ad-type", dest="ad_type", type=int, choices=[1, 2], default=None, help="ShrtFly ad type: 1 mainstream, 2 adult")
    p_short.set_defaults(func=cmd_shorten)

    p_short_links = sub.add_parser("shorten-links", help="Shorten stored driveseed links and save short URLs to DB")
    p_short_links.add_argument("--provider", choices=["auto", "shrinkearn", "shrtfly"], default="auto")
    p_short_links.add_argument("--limit", type=int, default=None)
    p_short_links.add_argument("--alias-prefix", default=None)
    p_short_links.add_argument("--ad-type", dest="ad_type", type=int, choices=[1, 2], default=None)
    p_short_links.set_defaults(func=cmd_shorten_links)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if not getattr(args, "command", None):
        parser.print_help()
        return 0

    try:
        return int(args.func(args))
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
