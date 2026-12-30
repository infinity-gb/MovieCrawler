from __future__ import annotations

import os
import re
from urllib.parse import parse_qsl, urlencode, urljoin, urlparse, urlunparse

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page, TimeoutError as PlaywrightTimeoutError

from config.settings import PROJECT_ROOT, settings
from crawler.human_behavior import human_scroll
from utils.logger import get_logger

logger = get_logger("crawler.discovery")

TRACKING_PARAMS = {
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
    "fbclid", "gclid", "dclid", "msclkid",
}

ASSET_EXT = (
    ".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg", ".ico",
    ".css", ".js", ".woff", ".woff2", ".mp4", ".mkv", ".pdf",
    ".json", ".xml",
)

IGNORED_HOSTS = (
    "facebook.com", "twitter.com", "x.com", "instagram.com",
    "t.me", "telegram.me", "youtube.com", "google.com",
    "doubleclick.net", "googlesyndication.com",
    "google-analytics.com", "googletagmanager.com",
)

IGNORED_PATH = (
    "/wp-json/", "/wp-content/", "/wp-includes/",
    "/feed/", "/tag/", "/category/", "/author/",
)

QUALITY_RE = re.compile(
    r"(480p|720p|1080p|2160p|4k|x264|x265|hevc|"
    r"telesync|web-?dl|webrip|bluray|brrip|hdrip|dvdrip|camrip)",
    re.IGNORECASE,
)

MOVIE_SLUG_RE = re.compile(
    r"((19|20)\d{2}|480p|720p|1080p|2160p|4k|x264|x265|hevc|"
    r"web-?dl|webrip|bluray|hindi|dual\s*audio|esubs|telesync)",
    re.IGNORECASE,
)

CATEGORY_PREFIXES = (
    "/movies/", "/movies-by-quality/", "/genre/", "/year/",
    "/quality/", "/tag/", "/category/", "/page/", "/wp-",
)

NAV_KEYWORDS = {
    "", "movies", "latest-movies", "bollywood", "hollywood",
    "south-movies", "hindi-movies", "tamil-movies", "telugu-movies",
    "marathi-movies", "adult-movies", "web-series", "tv-shows",
    "bluray", "genres", "genre", "year", "quality", "movies-by-quality",
    "contact", "dmca", "about", "privacy-policy", "request",
    "how-to-download", "telegram",
}

SESSION_CATEGORIES = ("bollywood", "hollywood")
STATE_FILE = PROJECT_ROOT / "data" / "session_category.txt"


def _strip_www(host: str) -> str:
    host = host.lower().strip()
    return host[4:] if host.startswith("www.") else host


def _same_host(a: str, b: str) -> bool:
    return _strip_www(a) == _strip_www(b)


def normalize_url(url: str) -> str:
    p = urlparse(url.strip())
    netloc = _strip_www(p.netloc)
    q = urlencode(
        [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True)
         if k.lower() not in TRACKING_PARAMS],
        doseq=True,
    )
    path = p.path or "/"
    if len(path) > 1 and path.endswith("/"):
        path = path.rstrip("/")
    return urlunparse((p.scheme.lower(), netloc, path, p.params, q, ""))


def is_valid_url(url: str) -> bool:
    p = urlparse(url)
    if p.scheme not in ("http", "https") or not p.netloc:
        return False
    host = _strip_www(p.netloc)
    if any(host == d or host.endswith("." + d) for d in IGNORED_HOSTS):
        return False
    pl = p.path.lower()
    if any(pl.endswith(e) for e in ASSET_EXT):
        return False
    if any(f in pl for f in IGNORED_PATH):
        return False
    return True


def dedupe(urls: list[str]) -> list[str]:
    seen, out = set(), []
    for u in urls:
        if u not in seen:
            seen.add(u)
            out.append(u)
    return out


def _wait_settle(page: Page, ms: int = 1500) -> None:
    if page.is_closed():
        return
    try:
        page.wait_for_load_state("domcontentloaded", timeout=5000)
    except PlaywrightError:
        pass
    if page.is_closed():
        return
    try:
        page.wait_for_timeout(ms)
    except PlaywrightError:
        pass


def scroll_page(page: Page, step: int = 700, pause_ms: int = 250, max_steps: int = 60) -> None:
    if page.is_closed():
        return
    try:
        logger.info("Human-scrolling page: %s", page.url)
    except PlaywrightError:
        return
    human_scroll(page, max_steps=max_steps)
    _wait_settle(page, 600)


def _safe_eval(page: Page, selector: str, expression: str, retries: int = 3):
    last = None
    for i in range(retries + 1):
        if page.is_closed():
            return []
        try:
            return page.eval_on_selector_all(selector, expression)
        except PlaywrightError as exc:
            last = exc
            m = str(exc).lower()
            if i < retries and (
                "execution context" in m
                or "navigation" in m
                or "detached" in m
            ):
                logger.warning("Eval failed (%d/%d): %s", i + 1, retries + 1, exc)
                _wait_settle(page, 1500)
                continue
            raise
    if last:
        raise last
    return []


def _goto(page: Page, url: str, wait_ms: int = 1500) -> bool:
    if page.is_closed():
        return False
    try:
        logger.info("Navigating: %s", url)
        page.goto(
            url,
            wait_until="domcontentloaded",
            timeout=settings.playwright_timeout_ms,
        )
        _wait_settle(page, wait_ms)
        return not page.is_closed()
    except PlaywrightError as exc:
        logger.warning("Navigation failed on %s: %s", url, exc)
        return False


def extract_anchor_items(page: Page) -> list[dict]:
    if page.is_closed():
        return []
    try:
        raw = _safe_eval(
            page,
            "a[href]",
            """els => els.map(e => ({
                href: e.getAttribute('href'),
                text: (e.innerText || e.textContent || '').trim(),
                title: e.getAttribute('title') || ''
            }))""",
        )
    except PlaywrightError:
        return []
    base = page.url
    out, seen = [], set()
    for e in raw:
        href = (e.get("href") or "").strip()
        if not href or href.startswith(("javascript:", "mailto:", "tel:", "#")):
            continue
        u = normalize_url(urljoin(base, href))
        if not is_valid_url(u) or u in seen:
            continue
        seen.add(u)
        out.append({
            "url": u,
            "text": e.get("text") or "",
            "title": e.get("title") or "",
        })
    return out


def choose_session_category() -> str:
    env = os.getenv("SESSION_CATEGORY", "").strip().lower()
    if env in SESSION_CATEGORIES:
        logger.info("Using SESSION_CATEGORY from env: %s", env)
        return env

    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    last = STATE_FILE.read_text().strip().lower() if STATE_FILE.exists() else ""
    nxt = "hollywood" if last == "bollywood" else "bollywood"
    STATE_FILE.write_text(nxt, encoding="utf-8")
    logger.info("Selected session category (alternating): %s", nxt)
    return nxt


def discover_target_sites(page: Page, category: str) -> list[str]:
    directory_url = f"https://www.modlist.in/?type={category}"
    if not _goto(page, directory_url, 2500):
        return []
    scroll_page(page)

    mod_host = "modlist.in"
    site_bases: list[str] = []
    for it in extract_anchor_items(page):
        p = urlparse(it["url"])
        host = _strip_www(p.netloc)
        if host == mod_host or not is_valid_url(it["url"]):
            continue
        site_bases.append(f"{p.scheme}://{p.netloc}")

    site_bases = dedupe(site_bases)

    if not site_bases:
        logger.info(
            "No external target site for '%s'; using modlist category page as target",
            category,
        )
        site_bases = [directory_url]

    logger.info("Category '%s' -> %d target(s)", category, len(site_bases))
    for s in site_bases[:10]:
        logger.info("  SITE: %s", s)
    return site_bases


def _is_movie_detail_url(url: str, site_host: str) -> bool:
    p = urlparse(url)
    host = _strip_www(p.netloc)

    if host == "modlist.in" and p.query:
        return False

    path = p.path.rstrip("/")
    if not path or path == "/":
        return False

    low = path.lower()
    for pref in CATEGORY_PREFIXES:
        if low.startswith(pref):
            return False

    last = low.rsplit("/", 1)[-1]
    if last in NAV_KEYWORDS:
        return False
    if len(last) < 15:
        return False
    if not (MOVIE_SLUG_RE.search(last) or last.count("-") >= 3):
        return False
    return True


def discover_movie_pages(page: Page, site_base: str) -> list[dict]:
    if not _goto(page, site_base, 2000):
        return []

    site_host = urlparse(site_base).netloc
    movies, seen = [], set()
    last_items: list[dict] = []

    for attempt in range(3):
        if page.is_closed():
            break
        scroll_page(page)
        items = extract_anchor_items(page)
        last_items = items
        for it in items:
            if it["url"] in seen:
                continue
            if _is_movie_detail_url(it["url"], site_host):
                seen.add(it["url"])
                movies.append(it)
        if movies:
            break
        logger.info("No movies yet on attempt %d; waiting and retrying...", attempt + 1)
        try:
            page.wait_for_timeout(2000)
        except PlaywrightError:
            break

    logger.info("Discovered %d movie detail pages on %s", len(movies), site_base)
    if not movies:
        logger.warning("Anchor sample on %s:", site_base)
        for it in last_items[:25]:
            logger.warning("  ANCHOR: %s | %s", (it["text"] or "")[:60], it["url"])
    return movies
