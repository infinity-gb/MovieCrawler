from __future__ import annotations

import os
from urllib.parse import urlparse

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page

from crawler.browser_manager import BrowserManager
from crawler.metadata_extractor import (
    extract_season_from_episode,
    parse_series_info,
)
from crawler.navigator import extract_quality_links, resolve_archive_url
from crawler.url_discovery import (
    choose_session_category,
    discover_movie_pages,
    discover_target_sites,
)
from database.manager import (
    add_task,
    get_episode_counts_by_season,
    get_next_pending_task,
    get_stored_seasons,
    get_quality_count,
    init_db,
    insert_download_link,
    mark_task_completed,
    mark_task_failed,
    mark_task_running,
    movie_exists,
    reset_running_tasks,
    upsert_movie,
)
from utils.logger import get_logger

logger = get_logger("crawler.coordinator")


def _should_skip_processed(url: str) -> bool:
    """Return True if SKIP_PROCESSED=1 and the movie already exists in DB."""
    if os.getenv("SKIP_PROCESSED", "0") != "1":
        return False
    return bool(movie_exists(url))


def _parse_allowed_seasons() -> set[int]:
    raw = os.getenv("SEASON_FILTER", "").strip()
    if not raw:
        return set()
    return {int(x.strip()) for x in raw.split(",") if x.strip().isdigit()}


def _ensure_page(page: Page, bm: BrowserManager | None) -> Page:
    if page is not None and not page.is_closed():
        return page
    if bm is not None:
        logger.warning("Page is closed; recreating via BrowserManager")
        return bm.new_page(block_ads=True)
    raise RuntimeError("Page closed and no BrowserManager available")


def _discover_and_enqueue(page, category: str) -> int:
    target_sites = discover_target_sites(page, category)
    if not target_sites:
        logger.warning("No target sites found for category %s", category)
        return 0

    target_site = target_sites[0]
    logger.info("Using target site: %s", target_site)

    movies = discover_movie_pages(page, target_site)
    if not movies:
        logger.warning("No movie detail pages found on %s", target_site)
        return 0

    added = 0
    skipped = 0
    for m in movies:
        if _should_skip_processed(m["url"]):
            logger.info("Skipping already processed: %s", m["url"])
            skipped += 1
            continue
        add_task(m["url"], task_type="movie_page")
        added += 1
    if skipped:
        logger.info("Skipped %d already-processed movie(s)", skipped)
    logger.info("Enqueued %d movie page task(s) from %s (skipped %d already-processed)", added, target_site, skipped)
    return added + skipped


def process_task(
    page: Page,
    task: dict,
    bm: BrowserManager | None = None,
) -> tuple[bool, Page]:
    task_id = int(task["id"])
    url = task["url"]
    task_type = (task.get("task_type") or "auto").lower()

    logger.info("Processing task id=%s type=%s url=%s", task_id, task_type, url)

    if task_type == "discover" or "modlist.in" in url.lower():
        page = _ensure_page(page, bm)
        parsed = urlparse(url)
        category = "bollywood"
        for part in parsed.query.split("&"):
            if part.startswith("type="):
                category = part.split("=", 1)[1].lower()
                break
        added = _discover_and_enqueue(page, category)
        if added > 0:
            return True, page
        logger.warning("Discovery task produced 0 movie tasks: %s", url)
        return False, page

    if task_type == "archive":
        page = _ensure_page(page, bm)
        results = resolve_archive_url(page, url)
        if not results:
            logger.warning("Archive task failed: %s", url)
            return False, page
        movie_id = upsert_movie(url, title=f"Archive {url}", is_series=True, total_seasons=None)
        for res in results:
            meta = res["meta"]
            insert_download_link(
                movie_id=movie_id,
                driveseed_url=res["driveseed_url"],
                quality=meta.quality,
                language=meta.language,
                file_name=meta.file_name,
                file_size=meta.size,
                episode=res.get("episode"),
                season=res.get("season"),
            )
        return True, page

    page = _ensure_page(page, bm)
    if _should_skip_processed(url):
        logger.info("Skipping already processed: %s", url)
        return True, page
    quality_links = extract_quality_links(page, url)
    if not quality_links:
        logger.warning("No quality links found for %s", url)
        return False, page

    allowed_seasons = _parse_allowed_seasons()
    season_entries = [q for q in quality_links if q.get("season") is not None]
    page_seasons = sorted({int(q["season"]) for q in season_entries if q.get("season")})
    page_qualities = sorted({q["quality"] for q in season_entries if q.get("quality")})
    page_total_seasons = max(page_seasons) if page_seasons else None

    if allowed_seasons and season_entries:
        quality_links = [q for q in quality_links if q.get("season") in allowed_seasons]
        logger.info("SEASON_FILTER=%s -> %d link(s)", sorted(allowed_seasons), len(quality_links))
        if not quality_links:
            logger.warning(
                "SEASON_FILTER=%s matched no Episode Links. Available: %s",
                sorted(allowed_seasons), page_seasons,
            )
            return False, page

    max_links_env = os.getenv("MAX_QUALITY_LINKS", "").strip()
    if max_links_env.isdigit() and int(max_links_env) > 0:
        max_links = int(max_links_env)
        quality_links = quality_links[:max_links]
        logger.info("MAX_QUALITY_LINKS=%d -> %d link(s)", max_links, len(quality_links))

    title = None
    try:
        h1 = page.locator("h1").first
        if h1.count() > 0:
            title = h1.inner_text().strip()
    except Exception:
        pass
    if not title:
        try:
            title = page.title().split(" - ")[0].strip()
        except Exception:
            title = None

    title_is_series, title_total, _ = parse_series_info(title)
    is_series = bool(season_entries) or title_is_series
    totals = [x for x in (page_total_seasons, title_total) if x is not None]
    total_seasons = max(totals) if totals else None

    movie_id = upsert_movie(
        url,
        title,
        is_series=is_series,
        total_seasons=total_seasons,
    )
    logger.info(
        "Stored movie id=%s type=%s total_seasons=%s title=%s",
        movie_id, "series" if is_series else "movie", total_seasons, (title or "")[:70],
    )

    resolved = 0
    for idx, q in enumerate(quality_links, 1):
        logger.info(
            "Resolving link %d/%d: S%s %s | %s",
            idx, len(quality_links),
            q.get("season"), q.get("quality") or "", q["url"],
        )

        results: list[dict] = []
        for attempt in range(1, 4):
            page = _ensure_page(page, bm)
            try:
                results = resolve_archive_url(
                    page,
                    q["url"],
                    source_entry={
                        "season": q.get("season"),
                        "quality": q.get("quality"),
                    },
                )
            except PlaywrightError as exc:
                msg = str(exc).lower()
                logger.warning("Resolve error attempt %d for %s: %s", attempt, q["url"], exc)
                results = []
                if (
                    page.is_closed()
                    or "closed" in msg
                    or "err_aborted" in msg
                    or "detached" in msg
                ):
                    if bm is not None:
                        try:
                            logger.warning("Browser/page unhealthy (%s); restarting browser", exc)
                            bm.restart()
                            page = bm.new_page(block_ads=True)
                        except PlaywrightError as exc2:
                            logger.warning("Restart failed: %s", exc2)
                            break
                    else:
                        break

            if results:
                break
            logger.warning("Attempt %d failed for %s; retrying...", attempt, q["url"])
            try:
                page = _ensure_page(page, bm)
                if not page.is_closed():
                    page.wait_for_timeout(4000)
            except PlaywrightError:
                pass

        if not results:
            logger.warning("Giving up on link: %s", q["url"])
            continue

        for res in results:
            meta = res["meta"]
            fn_lower = (meta.file_name or "").lower()
            if fn_lower.endswith(".zip"):
                logger.warning("Skipping zip result: %s", res.get("driveseed_url"))
                continue
            season_num = res.get("season")
            if season_num is None:
                season_num = extract_season_from_episode(res.get("episode"), meta.file_name)
            if season_num is None:
                season_num = q.get("season")
            insert_download_link(
                movie_id=movie_id,
                driveseed_url=res["driveseed_url"],
                quality=meta.quality,
                language=meta.language,
                file_name=meta.file_name,
                file_size=meta.size,
                episode=res.get("episode"),
                season=season_num,
            )
            resolved += 1

    qcount = get_quality_count(movie_id)
    logger.info("Stored %d link(s) for task id=%s; distinct qualities=%d", resolved, task_id, qcount)

    if is_series:
        stored_seasons = get_stored_seasons(movie_id)
        ep_counts = get_episode_counts_by_season(movie_id)
        logger.info(
            "Series progress: %d/%s seasons; episodes per season: %s",
            len(stored_seasons),
            total_seasons if total_seasons is not None else "?",
            ep_counts,
        )
        if total_seasons:
            missing = sorted(set(range(1, total_seasons + 1)) - set(stored_seasons))
            if missing:
                logger.warning("Missing seasons: %s", missing)

    return (resolved > 0), page


def run_pending_tasks(
    limit: int | None = None,
    category: str | None = None,
    auto_discover: bool = True,
) -> dict:
    init_db()
    reset_count = reset_running_tasks()
    if reset_count:
        logger.warning("Reset %d RUNNING task(s) to PENDING after interruption", reset_count)

    processed = 0
    succeeded = 0
    failed = 0

    with BrowserManager() as bm:
        page = bm.new_page(block_ads=True)

        if auto_discover and get_next_pending_task() is None:
            cat = (category or choose_session_category()).strip().lower()
            logger.info("No pending tasks; enqueueing discovery for category: %s", cat)
            add_task(f"https://www.modlist.in/?type={cat}", task_type="discover")

        while True:
            if limit is not None and processed >= limit:
                logger.info("Reached crawl limit: %d task(s)", limit)
                break

            task = get_next_pending_task()
            if task is None:
                logger.info("No more PENDING tasks")
                break

            task_id = int(task["id"])
            mark_task_running(task_id)
            processed += 1

            try:
                if page.is_closed():
                    logger.warning("Page closed before task id=%s; recreating...", task_id)
                    page = bm.new_page(block_ads=True)

                ok, page = process_task(page, task, bm=bm)
                if ok:
                    mark_task_completed(task_id)
                    succeeded += 1
                    logger.info("Task id=%s COMPLETED", task_id)
                else:
                    mark_task_failed(task_id, "No links resolved / task returned False")
                    failed += 1
                    logger.warning("Task id=%s FAILED", task_id)
            except PlaywrightError as exc:
                msg = str(exc)
                mark_task_failed(task_id, msg)
                failed += 1
                logger.warning("Task id=%s FAILED with Playwright error: %s", task_id, exc)
                try:
                    logger.warning("Restarting browser after Playwright error")
                    bm.restart()
                    page = bm.new_page(block_ads=True)
                except PlaywrightError as exc2:
                    logger.warning("Browser restart failed: %s", exc2)
            except Exception as exc:
                mark_task_failed(task_id, str(exc))
                failed += 1
                logger.warning("Task id=%s FAILED with unexpected error: %s", task_id, exc)

    summary = {
        "processed": processed,
        "succeeded": succeeded,
        "failed": failed,
    }
    logger.info("Crawl finished: %s", summary)
    return summary
