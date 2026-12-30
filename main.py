from __future__ import annotations

import os

from playwright.sync_api import Error as PlaywrightError

from config.connection import get_database_path, test_connection
from config.settings import settings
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
    get_episode_counts_by_season,
    get_movie_with_links,
    get_quality_count,
    get_stored_seasons,
    init_db,
    insert_download_link,
    movie_exists,
    upsert_movie,
)
from utils.logger import get_logger


def _parse_allowed_seasons() -> set[int]:
    raw = os.getenv("SEASON_FILTER", "").strip()
    if not raw:
        return set()
    return {int(x.strip()) for x in raw.split(",") if x.strip().isdigit()}


def main() -> int:
    logger = get_logger("main")
    logger.info("Starting MovieCrawler")
    logger.info("Environment: %s", settings.app_env)
    logger.info("Database path: %s", get_database_path())
    logger.info("Headless mode: %s", settings.headless)

    if not test_connection():
        logger.error("SQLite connection check: FAILED")
        return 1
    logger.info("SQLite connection check: OK")

    init_db()

    category = choose_session_category()
    logger.info("Session category: %s", category)

    skip_enabled = os.getenv("SKIP_PROCESSED", "0") == "1"
    logger.info("Skip already processed enabled: %s", skip_enabled)

    allowed_seasons = _parse_allowed_seasons()
    if allowed_seasons:
        logger.info("SEASON_FILTER active: %s", sorted(allowed_seasons))

    with BrowserManager() as bm:
        page = bm.new_page(block_ads=True)

        override_url = os.getenv("TARGET_URL", "").strip()
        if override_url:
            logger.info("TARGET_URL override: %s", override_url)
            movie_url = override_url
        else:
            target_sites = discover_target_sites(page, category)
            if not target_sites:
                logger.warning("No target sites found")
                return 0
            target_site = target_sites[0]
            logger.info("Using target site: %s", target_site)

            movies = discover_movie_pages(page, target_site)
            if not movies:
                logger.warning("No movie detail pages found")
                return 0

            chosen = None
            for m in movies:
                if skip_enabled and movie_exists(m["url"]):
                    logger.info("Skipping already processed: %s", m["url"])
                    continue
                chosen = m
                break

            if chosen is None:
                logger.info("All discovered items are already processed")
                return 0

            movie_url = chosen["url"]
            logger.info("Processing: %s", movie_url)

        quality_links = extract_quality_links(page, movie_url)
        if not quality_links:
            logger.warning("No quality links found for %s", movie_url)
            return 0

        season_entries = [q for q in quality_links if q.get("season") is not None]
        page_seasons = sorted({int(q["season"]) for q in season_entries if q.get("season")})
        page_qualities = sorted({q["quality"] for q in season_entries if q.get("quality")})
        page_total_seasons = max(page_seasons) if page_seasons else None

        if allowed_seasons and season_entries:
            before_n = len(quality_links)
            quality_links = [q for q in quality_links if q.get("season") in allowed_seasons]
            logger.info(
                "SEASON_FILTER=%s applied: %d -> %d link(s)",
                sorted(allowed_seasons), before_n, len(quality_links),
            )
            if not quality_links:
                logger.warning(
                    "SEASON_FILTER=%s matched no Episode Links. Available seasons: %s",
                    sorted(allowed_seasons), page_seasons,
                )
                return 0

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

        title_is_series, title_total, title_label = parse_series_info(title)
        is_series = bool(season_entries) or title_is_series
        totals = [x for x in (page_total_seasons, title_total) if x is not None]
        total_seasons = max(totals) if totals else None

        logger.info(
            "Detected content type: %s | page_seasons=%s | page_qualities=%s | blocks=%d | total_seasons=%s",
            "series" if is_series else "movie",
            page_seasons, page_qualities, len(season_entries), total_seasons,
        )

        if is_series and allowed_seasons and not season_entries:
            logger.warning(
                "SEASON_FILTER=%s was requested but no season blocks were parsed on the page; "
                "refusing to blindly crawl from Season 1.",
                sorted(allowed_seasons),
            )
            return 0

        movie_id = upsert_movie(
            movie_url,
            title,
            is_series=is_series,
            total_seasons=total_seasons,
        )
        logger.info(
            "Stored movie id=%s title=%s type=%s total_seasons=%s",
            movie_id, (title or "")[:70],
            "series" if is_series else "movie", total_seasons,
        )

        resolved = 0
        for idx, q in enumerate(quality_links, 1):
            logger.info(
                "Resolving link %d/%d: S%s %s | %s | %s",
                idx, len(quality_links),
                q.get("season"), q.get("quality") or "",
                q.get("text") or "",
                q["url"],
            )

            if page.is_closed():
                logger.warning("Page was closed; recreating new page...")
                page = bm.new_page(block_ads=True)

            results = []
            for attempt in range(1, 4):
                if page.is_closed():
                    logger.warning("Page closed before attempt %d; recreating/restarting...", attempt)
                    try:
                        page = bm.new_page(block_ads=True)
                    except PlaywrightError as exc:
                        logger.warning("new_page failed (%s); restarting browser", exc)
                        bm.restart()
                        page = bm.new_page(block_ads=True)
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
                    logger.warning("Resolve error on attempt %d for %s: %s", attempt, q["url"], exc)
                    results = []
                    if (
                        page.is_closed()
                        or "closed" in msg
                        or "err_aborted" in msg
                        or "detached" in msg
                    ):
                        logger.warning("Browser/page unhealthy (%s); full restart...", exc)
                        try:
                            bm.restart()
                            page = bm.new_page(block_ads=True)
                        except PlaywrightError as exc2:
                            logger.warning("Restart failed: %s", exc2)
                            break
                if results:
                    break
                logger.warning("Attempt %d failed for %s; retrying after backoff...", attempt, q["url"])
                try:
                    if not page.is_closed():
                        page.wait_for_timeout(5000 * attempt)
                    else:
                        import time; time.sleep(5 * attempt)
                except PlaywrightError:
                    import time; time.sleep(5 * attempt)

            if not results:
                logger.warning("Giving up on link: %s", q["url"])
                continue

            for res in results:
                meta = res["meta"]
                fn_lower = (meta.file_name or "").lower()
                url_lower = (res.get("driveseed_url") or "").lower()
                if fn_lower.endswith(".zip") or url_lower.endswith(".zip"):
                    logger.warning("Skipping zip/batch file result: %s", res.get("driveseed_url"))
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
                    episode=res["episode"],
                    season=season_num,
                )
                resolved += 1

        try:
            qcount = get_quality_count(movie_id)
        except Exception:
            qcount = -1
        logger.info("Stored %d link record(s); distinct qualities=%d", resolved, qcount)

        if is_series:
            try:
                stored_seasons = get_stored_seasons(movie_id)
                ep_counts = get_episode_counts_by_season(movie_id)
                logger.info(
                    "Series progress: %d/%s seasons stored; per-season episodes: %s",
                    len(stored_seasons),
                    total_seasons if total_seasons is not None else "?",
                    ep_counts,
                )
                if total_seasons:
                    missing = sorted(set(range(1, total_seasons + 1)) - set(stored_seasons))
                    if missing:
                        logger.warning("Missing seasons: %s (expected %d total)", missing, total_seasons)
            except Exception as exc:
                logger.warning("Could not compute season progress: %s", exc)

        db_state = get_movie_with_links(movie_url)
        if db_state:
            logger.info("DB movie: %s", db_state["movie"])
            for l in db_state["links"][:50]:
                logger.info("DB link: %s", l)
            if len(db_state["links"]) > 50:
                logger.info("... and %d more DB links", len(db_state["links"]) - 50)

    logger.info("Crawl run complete")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
