from __future__ import annotations

import os
import re
from urllib.parse import urlparse

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page, TimeoutError as PlaywrightTimeoutError

from config.settings import settings
from crawler.metadata_extractor import (
    DriveseedMetadata,
    extract_driveseed_metadata,
    extract_season_from_episode,
    parse_quality_language,
)
from crawler.url_discovery import (
    _goto,
    _wait_settle,
    extract_anchor_items,
    scroll_page,
)
from utils.logger import get_logger

try:
    from crawler.human_behavior import human_delay, human_mouse_move
except Exception:
    def human_delay(min_sec: float = 1.0, max_sec: float = 2.0) -> None:
        pass

    def human_mouse_move(page: Page, steps: int = 4) -> None:
        pass


logger = get_logger("crawler.navigator")

QUALITY_RE = re.compile(
    r"(480p|720p|1080p|2160p|4k|x264|x265|hevc|"
    r"telesync|web-?dl|webrip|bluray|brrip|hdrip|dvdrip|camrip)",
    re.IGNORECASE,
)

CHAIN_HOSTS = (
    "modpro.blog",
    "leechpro.blog",
    "driveseed.org",
    "thenaukriadda.in",
    "shrinkme",
    "shrtfly",
)

DIRECTORY_HOSTS = (
    "modlist.in",
    "mmodlist.org",
    "modlist.org",
)

AD_HOSTS = (
    "opera.com",
    "pwngames",
    "doubleclick.net",
    "googlesyndication.com",
    "googleadservices.com",
    "popads.net",
    "propellerads.com",
    "onclickads.net",
    "adsterra.com",
    "popcash.net",
)

STEP_LABELS = {
    "fast_server": [
        "Fast Server",
        "Fast Server (G-Drive)",
        "G-Drive",
        "Fast Download",
    ],
    "robot": [
        "Click here to continue",
        "I'm Not a Robot",
        "I'm not a robot",
        "Not a Robot",
    ],
    "generate": [
        "Generate Link",
        "Generate link",
        "Get Link",
    ],
    "continue": [
        "Click here to continue",
        "Continue",
        "Click to continue",
    ],
    "download": [
        "Go to download",
        "Go To Download",
        "Download Now",
        "Download",
    ],
}

_FIND_CLICKABLE_JS = r"""
(labels) => {
  const norm = s => (s || '').replace(/\s+/g, ' ').trim().toLowerCase();
  const wanted = labels.map(norm);
  const nodes = Array.from(document.querySelectorAll(
    'a, button, input[type="button"], input[type="submit"], [role="button"], [onclick], .maxbutton, .button, div, span, strong, p'
  ));
  let best = null, bestScore = -1, bestInfo = null;

  for (const el of nodes) {
    const style = window.getComputedStyle(el);
    if (style.display === 'none' || style.visibility === 'hidden' || el.offsetParent === null) continue;
    const rawText = (el.innerText || el.value || el.getAttribute('aria-label') || '').replace(/\s+/g, ' ').trim();
    const text = norm(rawText);
    if (!text) continue;

    let matchedLabel = null;
    for (const w of wanted) {
      if (text === w) { matchedLabel = w; break; }
    }
    if (!matchedLabel) {
      for (const w of wanted) {
        if (text.includes(w)) { matchedLabel = w; break; }
      }
    }
    if (!matchedLabel) continue;

    let clickable = el.closest('a, button, input[type="button"], input[type="submit"], [role="button"], [onclick]');
    if (!clickable) {
      let p = el;
      for (let i = 0; i < 4 && p; i++, p = p.parentElement) {
        const ps = window.getComputedStyle(p);
        if (p.tagName === 'A' || p.tagName === 'BUTTON' || p.hasAttribute('onclick') || ps.cursor === 'pointer') {
          clickable = p;
          break;
        }
      }
    }
    if (!clickable) {
      if (el.classList.contains('button') || el.classList.contains('maxbutton') || style.cursor === 'pointer') {
        clickable = el;
      }
    }
    if (!clickable) continue;

    let score = 0;
    if (text === matchedLabel) score += 100;
    const priority = wanted.indexOf(matchedLabel);
    if (priority >= 0) score += Math.max(0, 30 - priority * 5);
    const tag = clickable.tagName;
    if (tag === 'A' || tag === 'BUTTON' || tag === 'INPUT') score += 60;
    if (clickable.hasAttribute('onclick')) score += 30;
    if (window.getComputedStyle(clickable).cursor === 'pointer') score += 15;
    score -= Math.min(text.length, 200) * 0.1;
    if (el.tagName === 'STRONG' || el.tagName === 'SPAN') score -= 10;

    if (score > bestScore) {
      bestScore = score;
      best = clickable;
      const isAnchor = clickable.tagName === 'A' && clickable.href;
      bestInfo = {
        tag: clickable.tagName,
        text: (clickable.innerText || clickable.value || '').trim().slice(0, 120),
        href: isAnchor ? clickable.href : null,
        score: score
      };
    }
  }

  if (!best) return null;
  document.querySelectorAll('[data-mc-click-target]').forEach(e => e.removeAttribute('data-mc-click-target'));
  best.setAttribute('data-mc-click-target', '1');
  best.scrollIntoView({block: 'center', inline: 'center'});
  return bestInfo;
}
"""

_SERIES_TARGETS_JS = r"""
() => {
  const batchRe = /all\s*episodes?\s*batch|complete\s*series|all\s*episodes|batch/i;
  const epRe = /^(?:episode|ep\.?)\s*\d+$/i;
  const nodes = Array.from(document.querySelectorAll('a, button, [role="button"], [onclick], div, span, strong, h1, h2, h3, h4'));
  const out = [];
  for (const el of nodes) {
    const style = window.getComputedStyle(el);
    if (style.display === 'none' || style.visibility === 'hidden' || el.offsetParent === null) continue;
    const raw = (el.innerText || el.value || '').replace(/\s+/g, ' ').trim();
    if (!raw || raw.length > 80) continue;
    if (!batchRe.test(raw) && !epRe.test(raw)) continue;
    let clickable = el.closest('a, button, input[type="button"], [role="button"], [onclick]');
    if (!clickable) {
      let p = el;
      for (let i = 0; i < 4 && p; i++, p = p.parentElement) {
        const ps = window.getComputedStyle(p);
        if (p.tagName === 'A' || p.tagName === 'BUTTON' || p.hasAttribute('onclick') || ps.cursor === 'pointer') {
          clickable = p;
          break;
        }
      }
    }
    if (!clickable) {
      if (el.classList.contains('button') || style.cursor === 'pointer') clickable = el;
    }
    if (!clickable) continue;
    out.push({ text: raw, top: clickable.getBoundingClientRect().top });
  }
  const seen = new Set();
  const unique = [];
  for (const item of out) {
    if (seen.has(item.text)) continue;
    seen.add(item.text);
    unique.push(item);
  }
  unique.sort((a, b) => a.top - b.top);
  return unique.map(u => u.text);
}
"""

_SEASON_ENTRIES_JS = r"""
() => {
  const norm = s => (s || '').replace(/\s+/g, ' ').trim();
  const seasonRe = /(?:Season\s*|S0?)(\d{1,2})(?!\d)/i;
  const qualityRe = /(2160p|1080p|720p|480p|4K)/i;

  const anchors = Array.from(document.querySelectorAll('a[href]'));
  const raw = [];

  for (const a of anchors) {
    const style = window.getComputedStyle(a);
    if (style.display === 'none' || style.visibility === 'hidden' || a.offsetParent === null) continue;
    const atext = norm(a.innerText || a.textContent || '');
    if (!/Episode Links|Batch\/Zip File/i.test(atext)) continue;
    const href = (a.href || a.getAttribute('href') || '').trim();
    if (!href) continue;

    let labelText = '';
    let cur = a.parentElement;
    for (let depth = 0; depth < 5 && cur; depth++, cur = cur.parentElement) {
      const t = norm(cur.innerText || cur.textContent || '');
      if (!t || t.length > 350) continue;
      const epCount = (t.match(/Episode Links/gi) || []).length;
      if (epCount > 1) continue;
      if (seasonRe.test(t) && qualityRe.test(t)) {
        labelText = t;
        break;
      }
    }

    if (!labelText) {
      const aRect = a.getBoundingClientRect();
      const aTop = aRect.top + window.scrollY;
      let bestTop = -Infinity;
      const candidates = document.querySelectorAll('p, h1,h2,h3,h4,h5,h6, div, span, strong, b, li, td');
      for (const el of candidates) {
        if (el.contains(a) || a.contains(el)) continue;
        const st = window.getComputedStyle(el);
        if (st.display === 'none' || st.visibility === 'hidden') continue;
        const r = el.getBoundingClientRect();
        if (r.width === 0 && r.height === 0) continue;
        const top = r.top + window.scrollY;
        if (top > aTop + 5 || top < aTop - 400) continue;
        const t = norm(el.innerText || el.textContent || '');
        if (!t || t.length > 180) continue;
        const epCount = (t.match(/Episode Links/gi) || []).length;
        if (epCount > 1) continue;
        if (!seasonRe.test(t) || !qualityRe.test(t)) continue;
        if (top > bestTop) {
          bestTop = top;
          labelText = t;
        }
      }
    }

    if (!labelText) continue;
    const sm = labelText.match(seasonRe);
    const qm = labelText.match(qualityRe);
    if (!sm || !qm) continue;

    const season = parseInt(sm[1], 10);
    const quality = qm[1];
    const kind = /Batch\/Zip|Zip File/i.test(atext) ? 'batch' : 'episodes';

    raw.push({
      season: season,
      quality: quality,
      label: labelText,
      kind: kind,
      url: href
    });
  }

  const groups = {};
  for (const r of raw) {
    if (!r.url || !r.season) continue;
    const key = r.season + '|' + r.label;
    if (!groups[key]) {
      groups[key] = {
        season: r.season,
        quality: r.quality,
        label: r.label,
        episode_url: null,
        batch_url: null
      };
    }
    if (r.kind === 'episodes') groups[key].episode_url = r.url;
    else groups[key].batch_url = r.url;
  }

  const out = Object.values(groups);
  out.sort((a, b) => (a.season - b.season) || a.label.localeCompare(b.label));
  return out;
}
"""

_LIST_ITEMS_JS = r"""
() => {
  const out = [];
  const seen = new Set();
  const nodes = Array.from(document.querySelectorAll(
    '.list-group-item, a.list-group-item, .list-group a, a[href*="/file/"], a[href*="/r?"]'
  ));
  for (const el of nodes) {
    const style = window.getComputedStyle(el);
    if (style.display === 'none' || style.visibility === 'hidden') continue;
    let a = null;
    if (el.tagName === 'A' && el.getAttribute('href')) {
      a = el;
    } else {
      a = el.querySelector('a[href*="/file/"], a[href*="/r?"], a[href]') || el.closest('a[href]');
    }
    if (!a) continue;
    const href = (a.getAttribute('href') || '').trim();
    if (!href) continue;
    const low = href.toLowerCase();
    if (!(low.includes('/file/') || low.includes('/r?') || low.includes('driveseed.org/file/') || low.includes('driveseed.org/r?'))) continue;
    if (seen.has(href)) continue;
    const row = el.closest('.list-group-item') || el;
    const text = (row.innerText || a.innerText || '').trim().replace(/\s+/g, ' ');
    seen.add(href);
    out.push({ href, text });
  }
  return out;
}
"""

_LIST_COUNT_JS = r"""
() => {
  const nodes = document.querySelectorAll('.list-group-item, a.list-group-item, a[href*="/file/"], a[href*="/r?"]');
  return nodes.length;
}
"""


def _strip_www(host: str) -> str:
    host = host.lower().strip()
    return host[4:] if host.startswith("www.") else host


def _same_site(host_a: str, host_b: str) -> bool:
    a, b = _strip_www(host_a), _strip_www(host_b)
    return a == b or a.endswith("." + b) or b.endswith("." + a)


def _base_url(u: str) -> str:
    p = urlparse(u)
    return f"{p.scheme}://{p.netloc}{p.path}"


def _is_chain_url(url: str) -> bool:
    if not url:
        return False
    host = _strip_www(urlparse(url).netloc)
    return bool(host) and any(h in host for h in CHAIN_HOSTS)


def _is_ad_url(url: str) -> bool:
    if not url:
        return False
    host = _strip_www(urlparse(url).netloc)
    return bool(host) and any(h in host for h in AD_HOSTS)


def _is_driveseed_target(url: str) -> bool:
    if not url:
        return False
    low = url.lower()
    return "driveseed.org/file/" in low or "driveseed.org/list/" in low


def _is_blank_or_loading(url: str) -> bool:
    if not url:
        return True
    low = url.lower()
    return (
        low == "about:blank"
        or low.startswith("chrome://")
        or low.startswith("data:")
        or low.startswith("edge://")
    )


def _close_ad_popups(context) -> None:
    try:
        pages = list(context.pages)
    except PlaywrightError:
        return
    for p in pages:
        try:
            pu = p.url
        except PlaywrightError:
            continue
        if _is_ad_url(pu):
            logger.info("Closing ad popup: %s", pu[:100])
            try:
                p.close()
            except PlaywrightError:
                pass


def _close_extra_pages_except(context, keep: Page) -> None:
    try:
        pages = list(context.pages)
    except PlaywrightError:
        return
    for p in pages:
        if p is keep:
            continue
        try:
            p.close()
        except PlaywrightError:
            pass


def _looks_like_quality_link(item: dict, movie_host: str) -> bool:
    url = item.get("url", "")
    host = _strip_www(urlparse(url).netloc)
    if not host:
        return False
    if _same_site(host, movie_host):
        return False
    if any(d in host for d in DIRECTORY_HOSTS):
        return False
    if any(h in host for h in CHAIN_HOSTS):
        return True
    if "/archives/" in url.lower() and host != _strip_www(movie_host):
        return True
    blob = f"{item.get('text','')} {item.get('title','')} {url}"
    return bool(QUALITY_RE.search(blob))


def _parse_season_filter() -> set[int]:
    raw = os.getenv("SEASON_FILTER", "").strip()
    if not raw:
        return set()
    return {int(x.strip()) for x in raw.split(",") if x.strip().isdigit()}


def extract_season_entries(page: Page) -> list[dict]:
    if page.is_closed():
        return []
    try:
        raw = page.evaluate(_SEASON_ENTRIES_JS)
    except PlaywrightError as exc:
        logger.warning("extract_season_entries eval failed: %s", exc)
        return []
    if not raw:
        return []
    blocks: list[dict] = []
    for r in raw:
        if not isinstance(r, dict):
            continue
        season = r.get("season")
        if not season:
            continue
        blocks.append({
            "season": int(season),
            "quality": r.get("quality"),
            "label": r.get("label") or "",
            "episode_url": r.get("episode_url"),
            "batch_url": r.get("batch_url"),
        })
    return blocks


def extract_quality_links(page: Page, movie_url: str) -> list[dict]:
    if not _goto(page, movie_url, 2000):
        return []
    human_delay(1.0, 2.5)
    scroll_page(page)
    human_mouse_move(page, 4)

    allowed_seasons = _parse_season_filter()

    blocks = extract_season_entries(page)
    if blocks:
        logger.info(
            "Series page %s -> %d season block(s); allowed_seasons=%s",
            movie_url, len(blocks), sorted(allowed_seasons) if allowed_seasons else "ALL",
        )
        out: list[dict] = []
        seen: set[str] = set()
        skipped_batch = 0
        skipped_season = 0

        for b in blocks:
            season = b.get("season")
            if allowed_seasons and season not in allowed_seasons:
                skipped_season += 1
                continue
            url = b.get("episode_url")
            if not url:
                if b.get("batch_url"):
                    skipped_batch += 1
                continue
            if url in seen:
                continue
            seen.add(url)
            out.append({
                "url": url,
                "text": "Episode Links",
                "title": b.get("label") or "",
                "season": season,
                "quality": b.get("quality"),
                "season_label": b.get("label"),
                "kind": "episodes",
            })
            logger.info(
                "  SEASON: S%s | %s | Episode Links | %s",
                season, (b.get("label") or "")[:95], url,
            )

        if skipped_season:
            logger.info("SEASON_FILTER skipped %d season block(s) not in %s", skipped_season, sorted(allowed_seasons))
        if skipped_batch:
            logger.info("Ignored %d Batch/Zip File link(s) on series page", skipped_batch)
        logger.info("Series page %s -> %d Episode Links selected", movie_url, len(out))
        return out

    movie_host = urlparse(movie_url).netloc
    items = extract_anchor_items(page)

    quality_links: list[dict] = []
    seen: set[str] = set()
    for it in items:
        if it["url"] in seen:
            continue
        blob = f"{it.get('text','')} {it.get('title','')}"
        if re.search(r"Batch/Zip|Zip File", blob, re.I):
            logger.info("  SKIP Batch/Zip link: %s", it["url"])
            continue
        if _looks_like_quality_link(it, movie_host):
            seen.add(it["url"])
            quality_links.append(it)

    logger.info("Movie page %s -> %d quality link(s)", movie_url, len(quality_links))
    for q in quality_links[:15]:
        logger.info("  QUALITY: %s | %s", (q["text"] or "")[:60], q["url"])

    if not quality_links:
        logger.warning("No quality links found on %s; anchor sample:", movie_url)
        for it in items[:25]:
            logger.warning("  ANCHOR: %s | %s", (it["text"] or "")[:60], it["url"])
    return quality_links


def _mark_clickable(page: Page, labels: list[str]) -> dict | None:
    if page.is_closed():
        return None
    try:
        return page.evaluate(_FIND_CLICKABLE_JS, labels)
    except PlaywrightError as exc:
        logger.debug("clickable eval error: %s", exc)
        return None


def _clear_marker(page: Page) -> None:
    if page.is_closed():
        return
    try:
        page.evaluate("document.querySelectorAll('[data-mc-click-target]').forEach(e => e.removeAttribute('data-mc-click-target'))")
    except PlaywrightError:
        pass


def _find_element_info(page: Page, labels: list[str], timeout_ms: int = 15000, poll_ms: int = 500) -> dict | None:
    loops = max(1, timeout_ms // poll_ms)
    for _ in range(loops):
        if page.is_closed():
            return None
        info = _mark_clickable(page, labels)
        if info is not None:
            return info
        try:
            page.wait_for_timeout(poll_ms)
        except PlaywrightError:
            return None
    return None


def _click_marked(page: Page, timeout_ms: int = 5000) -> bool:
    if page.is_closed():
        return False
    loc = page.locator('[data-mc-click-target="1"]').first
    try:
        loc.click(timeout=timeout_ms)
        return True
    except (PlaywrightTimeoutError, PlaywrightError) as exc:
        logger.warning("Normal click blocked/failed (%s); trying JS click", exc)
        if page.is_closed():
            return False
        try:
            loc.evaluate("el => el.click()")
            return True
        except PlaywrightError as exc2:
            logger.warning("JS click also failed: %s", exc2)
            return False


def _click_label(page: Page, labels: list[str], timeout_ms: int = 15000, poll_ms: int = 500) -> bool:
    loops = max(1, timeout_ms // poll_ms)
    for _ in range(loops):
        if page.is_closed():
            return False
        info = _mark_clickable(page, labels)
        if info is not None:
            try:
                if _click_marked(page, timeout_ms=5000):
                    logger.info(
                        "Clicked: tag=%s text='%s' href=%s",
                        info.get("tag"), (info.get("text") or "")[:60], info.get("href"),
                    )
                    return True
            finally:
                _clear_marker(page)
        try:
            page.wait_for_timeout(poll_ms)
        except PlaywrightError:
            return False
    return False


def _wait_for_any_label(page: Page, labels: list[str], timeout_ms: int = 30000, poll_ms: int = 500) -> bool:
    loops = max(1, timeout_ms // poll_ms)
    for _ in range(loops):
        if page.is_closed():
            return False
        for label in labels:
            try:
                if page.get_by_text(re.compile(re.escape(label), re.I)).count() > 0:
                    return True
            except PlaywrightError:
                pass
        try:
            page.wait_for_timeout(poll_ms)
        except PlaywrightError:
            return False
    return False


def _click_and_follow(
    page: Page,
    labels: list[str],
    click_timeout_ms: int = 15000,
    wait_after_ms: int = 20000,
    poll_ms: int = 500,
) -> Page | None:
    if page.is_closed():
        return None
    info = _find_element_info(page, labels, timeout_ms=click_timeout_ms, poll_ms=poll_ms)
    if info is None:
        logger.warning("No clickable element matching %s on %s", labels, page.url)
        return None

    href = (info.get("href") or "").strip()

    if href and not href.startswith(("javascript:", "#")) and _is_chain_url(href):
        logger.info(
            "Direct navigating to href: tag=%s text='%s' href=%s",
            info.get("tag"), (info.get("text") or "")[:50], href[:120],
        )
        _clear_marker(page)
        for attempt in range(1, 3):
            if page.is_closed():
                return None
            try:
                page.goto(href, wait_until="domcontentloaded", timeout=settings.playwright_timeout_ms)
                _wait_settle(page, 1500)
                logger.info("Navigated to: %s", page.url)
                return page
            except PlaywrightError as exc:
                logger.warning("Direct goto attempt %d failed (%s)", attempt, exc)
                try:
                    page.wait_for_timeout(3000)
                except PlaywrightError:
                    pass
        logger.warning("Direct goto failed twice; falling back to click")

    context = page.context
    new_pages: list[Page] = []

    def on_new_page(p: Page) -> None:
        new_pages.append(p)

    context.on("page", on_new_page)
    try:
        before_base = _base_url(page.url)
        clicked = _click_marked(page, timeout_ms=5000)
        _clear_marker(page)
        if not clicked:
            return None

        loops = max(1, wait_after_ms // poll_ms)
        for _ in range(loops):
            if page.is_closed():
                for p in list(new_pages):
                    try:
                        if _is_chain_url(p.url):
                            return p
                    except PlaywrightError:
                        continue
                return None

            _close_ad_popups(context)

            chosen: Page | None = None
            for p in list(new_pages):
                if p.is_closed():
                    continue
                try:
                    pu = p.url or ""
                except PlaywrightError:
                    pu = ""
                if _is_chain_url(pu):
                    chosen = p
                    break
                if _is_ad_url(pu):
                    logger.info("Closing ad popup: %s", pu[:100])
                    try:
                        p.close()
                    except PlaywrightError:
                        pass
                # blank/loading or unknown: keep waiting, do NOT close

            if chosen is not None:
                try:
                    chosen.wait_for_load_state("domcontentloaded", timeout=15000)
                except PlaywrightError:
                    pass
                logger.info("Switched to popup: %s", chosen.url)
                return chosen

            try:
                cur_base = _base_url(page.url)
            except PlaywrightError:
                cur_base = before_base
            if cur_base != before_base:
                try:
                    page.wait_for_load_state("domcontentloaded", timeout=10000)
                except PlaywrightError:
                    pass
                logger.info("Navigated to: %s", page.url)
                return page

            try:
                page.wait_for_timeout(poll_ms)
            except PlaywrightError:
                pass

        logger.info("No navigation/popup within wait; staying on: %s", page.url)
        return page
    finally:
        try:
            context.remove_listener("page", on_new_page)
        except PlaywrightError:
            pass


def detect_series_targets(page: Page) -> list[str]:
    if page.is_closed():
        return []
    try:
        targets = page.evaluate(_SERIES_TARGETS_JS)
    except PlaywrightError as exc:
        logger.warning("detect_series_targets eval failed: %s", exc)
        return []
    if not targets:
        return []
    batch = [t for t in targets if "batch" in t.lower() or "all episodes" in t.lower()]
    eps = [t for t in targets if t not in batch]
    eps.sort(key=lambda s: int(re.search(r"\d+", s).group()) if re.search(r"\d+", s) else 0)
    return batch + eps


def _wait_for_list_items(page: Page, timeout_ms: int = 15000, poll_ms: int = 500) -> bool:
    loops = max(1, timeout_ms // poll_ms)
    for _ in range(loops):
        if page.is_closed():
            return False
        try:
            cnt = page.evaluate(_LIST_COUNT_JS)
            if cnt and int(cnt) > 0:
                return True
        except PlaywrightError:
            pass
        try:
            page.wait_for_timeout(poll_ms)
        except PlaywrightError:
            return False
    return False


def extract_list_items(page: Page) -> list[dict]:
    if page.is_closed():
        return []
    try:
        raw = page.evaluate(_LIST_ITEMS_JS)
    except PlaywrightError as exc:
        logger.warning("extract_list_items eval failed: %s", exc)
        return []

    results: list[dict] = []
    for item in raw:
        href = (item.get("href") or "").strip()
        text = (item.get("text") or "").strip()
        if not href:
            continue

        m = re.match(r"(.+?)\s*\[([^\]]+)\]\s*$", text)
        if m:
            file_name = m.group(1).strip()
            file_size = m.group(2).strip()
        else:
            file_name = text
            size_m = re.search(r"\[([^\]]+)\]", text)
            file_size = size_m.group(1).strip() if size_m else None

        quality, language = parse_quality_language(file_name)
        results.append({
            "href": href,
            "file_name": file_name,
            "file_size": file_size,
            "quality": quality,
            "language": language,
        })
    return results


def _click_series_tab_and_wait(page: Page, label: str, timeout_ms: int = 10000, poll_ms: int = 300) -> Page | None:
    if page.is_closed():
        return None

    info = _find_element_info(page, [label], timeout_ms=timeout_ms, poll_ms=poll_ms)
    if info is None:
        try:
            cur = page.url if not page.is_closed() else "(closed)"
        except PlaywrightError:
            cur = "(closed)"
        logger.warning("Series label '%s' not found/clickable on %s", label, cur)
        return None

    href = (info.get("href") or "").strip()

    # Direct navigation for chain hrefs (e.g., Episode N -> thenaukriadda)
    if href and not href.startswith(("javascript:", "#")) and _is_chain_url(href):
        logger.info(
            "Direct navigating for series label '%s': tag=%s href=%s",
            label, info.get("tag"), href[:120],
        )
        _clear_marker(page)
        for attempt in range(1, 3):
            if page.is_closed():
                return None
            try:
                page.goto(href, wait_until="domcontentloaded", timeout=settings.playwright_timeout_ms)
                _wait_settle(page, 1500)
                logger.info("Navigated to: %s", page.url)
                return page
            except PlaywrightError as exc:
                logger.warning("Direct goto for series label '%s' attempt %d failed: %s", label, attempt, exc)
                try:
                    page.wait_for_timeout(3000)
                except PlaywrightError:
                    pass
        logger.warning("Direct goto failed twice for series label '%s'", label)
        return None

    context = page.context
    new_pages: list[Page] = []

    def on_new_page(p: Page) -> None:
        new_pages.append(p)

    context.on("page", on_new_page)
    try:
        before_base = _base_url(page.url)
        clicked = _click_label(page, [label], timeout_ms=timeout_ms)
        if not clicked:
            return None

        loops = max(1, timeout_ms // poll_ms)
        for _ in range(loops):
            _close_ad_popups(context)

            # Check newly opened tabs
            for p in list(new_pages):
                if p.is_closed():
                    continue
                try:
                    pu = p.url or ""
                except PlaywrightError:
                    pu = ""
                if _is_chain_url(pu):
                    try:
                        p.wait_for_load_state("domcontentloaded", timeout=10000)
                    except PlaywrightError:
                        pass
                    logger.info("Series label '%s' opened chain popup: %s", label, p.url)
                    for other in list(new_pages):
                        if other is not p and not other.is_closed():
                            try:
                                other.close()
                            except PlaywrightError:
                                pass
                    return p
                if _is_ad_url(pu):
                    logger.info("Closing ad popup from series label '%s': %s", label, pu[:100])
                    try:
                        p.close()
                    except PlaywrightError:
                        pass
                # Blank/loading: keep waiting

            if page.is_closed():
                for p in list(new_pages):
                    if p.is_closed():
                        continue
                    try:
                        if _is_chain_url(p.url):
                            return p
                    except PlaywrightError:
                        continue
                return None

            try:
                cur_base = _base_url(page.url)
            except PlaywrightError:
                cur_base = before_base
            if cur_base != before_base:
                try:
                    page.wait_for_load_state("domcontentloaded", timeout=8000)
                except PlaywrightError:
                    pass
                logger.info("Series label '%s' navigated to: %s", label, page.url)
                return page

            # Only accept a real clickable Fast Server element on the same page
            fs_info = _find_element_info(page, STEP_LABELS["fast_server"], timeout_ms=800, poll_ms=200)
            if fs_info is not None:
                logger.info("Series label '%s' revealed clickable Fast Server on same page", label)
                return page

            try:
                page.wait_for_timeout(poll_ms)
            except PlaywrightError:
                return None

        # Final check for any new tab that became chain URL
        for p in list(new_pages):
            if not p.is_closed():
                try:
                    if _is_chain_url(p.url):
                        return p
                except PlaywrightError:
                    pass

        try:
            cur = page.url if not page.is_closed() else "(closed)"
        except PlaywrightError:
            cur = "(closed)"
        logger.info("After series label '%s' click, no chain page detected (current: %s)", label, cur)
        return None
    finally:
        try:
            context.remove_listener("page", on_new_page)
        except PlaywrightError:
            pass


def _resolve_chain_from_current_page(page: Page) -> list[dict] | None:
    if page.is_closed():
        return None

    if "thenaukriadda" not in page.url.lower():
        next_page = _click_and_follow(
            page,
            STEP_LABELS["fast_server"],
            click_timeout_ms=15000,
            wait_after_ms=15000,
        )
        if next_page is None:
            logger.warning("Fast Server click failed on %s", page.url)
            return None
        page = next_page
        logger.info("After Fast Server: %s", page.url)
    else:
        logger.info("Already on thenaukriadda: %s", page.url)

    if page.is_closed():
        return None

    robot_info = _find_element_info(page, STEP_LABELS["robot"], timeout_ms=15000)
    if robot_info is not None:
        if _click_marked(page, timeout_ms=5000):
            logger.info(
                "Clicked robot: tag=%s text='%s'",
                robot_info.get("tag"), (robot_info.get("text") or "")[:60],
            )
        else:
            logger.warning("Robot click failed")
        _clear_marker(page)
        _wait_settle(page, 2000)
    else:
        logger.warning("Robot button not found (continuing) on %s", page.url)

    next_page = _click_and_follow(
        page,
        STEP_LABELS["generate"],
        click_timeout_ms=20000,
        wait_after_ms=12000,
    )
    if next_page is None:
        logger.warning("Generate Link click failed on %s", page.url)
        return None
    page = next_page
    logger.info("After Generate Link: %s", page.url)

    if not _wait_for_any_label(page, STEP_LABELS["continue"], timeout_ms=45000):
        logger.warning("Continue did not appear (current: %s)", page.url)
        return None

    next_page = _click_and_follow(
        page,
        STEP_LABELS["continue"],
        click_timeout_ms=15000,
        wait_after_ms=12000,
    )
    if next_page is None:
        logger.warning("Continue click failed on %s", page.url)
        return None
    page = next_page
    logger.info("After Continue: %s", page.url)

    next_page = _click_and_follow(
        page,
        STEP_LABELS["download"],
        click_timeout_ms=20000,
        wait_after_ms=15000,
    )
    if next_page is None:
        logger.warning("'Go to download' click failed on %s", page.url)
        return None
    page = next_page
    logger.info("After Go to download: %s", page.url)

    target_page = None
    target_url = None
    context = page.context

    wait_pages: list[Page] = []

    def _on_wait_page(p: Page) -> None:
        wait_pages.append(p)

    context.on("page", _on_wait_page)
    try:
        for _ in range(80):
            _close_ad_popups(context)

            if not page.is_closed():
                try:
                    u = page.url
                except PlaywrightError:
                    u = ""
                if _is_driveseed_target(u):
                    target_page = page
                    target_url = u
                    break

            if not target_url:
                for p in list(wait_pages):
                    if p.is_closed():
                        continue
                    try:
                        pu = p.url
                    except PlaywrightError:
                        continue
                    if _is_driveseed_target(pu):
                        target_page = p
                        target_url = pu
                        break

            if target_url:
                break

            if page.is_closed():
                break

            try:
                page.wait_for_timeout(500)
            except PlaywrightError:
                break
    finally:
        try:
            context.remove_listener("page", _on_wait_page)
        except PlaywrightError:
            pass

    if not target_url or target_page is None or target_page.is_closed():
        try:
            cur = page.url if not page.is_closed() else "(closed)"
        except PlaywrightError:
            cur = "(closed)"
        logger.warning("Did not reach driveseed.org (current: %s)", cur)
        return None

    logger.info("Resolved driveseed URL: %s", target_url)

    if "/list/" in target_url.lower():
        logger.info("Driveseed list page detected; extracting episodes...")
        scroll_page(target_page)
        _wait_settle(target_page, 1000)

        if not _wait_for_list_items(target_page, timeout_ms=15000):
            logger.warning("List items did not appear within timeout on %s", target_url)

        items = extract_list_items(target_page)
        if not items:
            logger.warning("No list items found on %s", target_url)
            return None

        results: list[dict] = []
        for idx, item in enumerate(items, 1):
            if target_page.is_closed():
                try:
                    target_page = context.new_page()
                    target_page.set_default_timeout(settings.playwright_timeout_ms)
                    logger.warning("Recreated page for list items")
                except PlaywrightError as exc:
                    logger.warning("Context closed while recreating list page: %s", exc)
                    break

            file_href = item["href"]
            if not file_href.startswith("http"):
                if file_href.startswith("/"):
                    file_url = "https://driveseed.org" + file_href
                else:
                    file_url = "https://driveseed.org/" + file_href
            else:
                file_url = file_href

            logger.info("List item %d/%d: %s -> %s", idx, len(items), item["file_name"], file_url)

            meta = DriveseedMetadata(
                file_name=item["file_name"],
                format=None,
                size=item["file_size"],
                quality=item["quality"],
                language=item["language"],
            )

            try:
                if _goto(target_page, file_url, wait_ms=1500):
                    for _ in range(30):
                        if target_page.is_closed():
                            break
                        try:
                            cur = target_page.url.lower()
                        except PlaywrightError:
                            cur = ""
                        if "/file/" in cur:
                            break
                        try:
                            body = target_page.inner_text("body")
                            if re.search(r"Name\s*:", body, re.I):
                                break
                        except PlaywrightError:
                            pass
                        try:
                            target_page.wait_for_timeout(500)
                        except PlaywrightError:
                            break

                    if not target_page.is_closed():
                        extracted = extract_driveseed_metadata(target_page)
                        if extracted.file_name:
                            meta = extracted
            except PlaywrightError as exc:
                logger.warning("Failed to open %s: %s", file_url, exc)

            final_url = file_url
            if not target_page.is_closed():
                try:
                    if "/file/" in target_page.url.lower():
                        final_url = target_page.url
                except PlaywrightError:
                    pass

            combined_name = item["file_name"] or meta.file_name or ""
            m_se = re.search(r"S(\d{1,2})E(\d{1,2})", combined_name, re.I)
            if m_se:
                episode = f"S{int(m_se.group(1)):02d}E{int(m_se.group(2)):02d}"
            else:
                m_ep = re.search(r"Episode\s*(\d+)", combined_name, re.I)
                if m_ep:
                    episode = f"Episode {int(m_ep.group(1))}"
                else:
                    episode = f"Episode {idx}"

            season = extract_season_from_episode(episode, meta.file_name or item["file_name"])

            results.append({
                "driveseed_url": final_url,
                "meta": meta,
                "episode": episode,
                "season": season,
            })

        logger.info("List page produced %d episode results", len(results))
        return results

    if target_page.is_closed():
        return None
    meta = extract_driveseed_metadata(target_page)
    combined_name = meta.file_name or ""
    m_se = re.search(r"S(\d{1,2})E(\d{1,2})", combined_name, re.I)
    episode = None
    season = None
    if m_se:
        episode = f"S{int(m_se.group(1)):02d}E{int(m_se.group(2)):02d}"
        season = int(m_se.group(1))
    return [{
        "driveseed_url": target_url,
        "meta": meta,
        "episode": episode,
        "season": season,
    }]


def _resolve_series_target(page: Page, label: str) -> list[dict] | None:
    next_page = _click_series_tab_and_wait(page, label, timeout_ms=10000)
    if next_page is None:
        try:
            cur = page.url if not page.is_closed() else "(closed)"
        except PlaywrightError:
            cur = "(closed)"
        logger.warning("Could not resolve series label '%s' on %s", label, cur)
        return None
    page = next_page
    logger.info("After clicking series label '%s': %s", label, page.url)
    return _resolve_chain_from_current_page(page)


def _resolve_archive_url_inner(page: Page, archive_url: str) -> list[dict]:
    if page.is_closed():
        return []
    if not _goto(page, archive_url, 2000):
        return []

    scroll_page(page)
    _wait_settle(page, 1000)
    if page.is_closed():
        return []

    series_targets = detect_series_targets(page)
    if not series_targets:
        res = _resolve_chain_from_current_page(page)
        return res if res else []

    batch_labels = [
        t for t in series_targets
        if "batch" in t.lower() or "all episodes" in t.lower()
    ]
    episode_labels = [t for t in series_targets if t not in batch_labels]

    if batch_labels:
        selected = [batch_labels[0]]
        if episode_labels:
            logger.info(
                "ALL EPISODES BATCH present -> using ONLY '%s'; skipping %d individual Episode button(s)",
                batch_labels[0], len(episode_labels),
            )
    else:
        selected = episode_labels
        if selected:
            logger.warning(
                "No ALL EPISODES BATCH found; falling back to individual Episode buttons: %s",
                selected,
            )

    logger.info(
        "Series archive %s -> targets=%s selected=%d",
        archive_url, series_targets, len(selected),
    )

    results: list[dict] = []
    for idx, label in enumerate(selected, 1):
        logger.info("Series target %d/%d: %s", idx, len(selected), label)
        res = None
        for attempt in range(1, 4):
            if page.is_closed():
                logger.warning("Page closed during series archive %s", archive_url)
                break
            if attempt > 1 or results or idx > 1:
                if not _goto(page, archive_url, 1500):
                    break
                scroll_page(page)
                _wait_settle(page, 800)
                if page.is_closed():
                    break
            res = _resolve_series_target(page, label)
            if res:
                break
            logger.warning("Attempt %d failed for series target '%s'", attempt, label)
            try:
                if not page.is_closed():
                    page.wait_for_timeout(4000)
            except PlaywrightError:
                break
        if res:
            for item in res:
                if item.get("episode") is None:
                    item["episode"] = label
                if item.get("season") is None:
                    meta = item.get("meta")
                    item["season"] = extract_season_from_episode(
                        item.get("episode"), meta.file_name if meta else None
                    )
            results.extend(res)
            try:
                _close_extra_pages_except(page.context, page)
            except PlaywrightError:
                pass
        else:
            logger.warning("Giving up on series target '%s' for %s", label, archive_url)
    return results


def resolve_archive_url(
    page: Page,
    archive_url: str,
    source_entry: dict | None = None,
) -> list[dict]:
    results = _resolve_archive_url_inner(page, archive_url)
    if not results:
        return results
    fallback_season = source_entry.get("season") if source_entry else None
    fallback_quality = source_entry.get("quality") if source_entry else None
    for res in results:
        if res.get("season") is None and fallback_season is not None:
            res["season"] = fallback_season
        meta = res.get("meta")
        if meta is not None and not getattr(meta, "quality", None) and fallback_quality:
            meta.quality = fallback_quality
    return results


def resolve_to_driveseed(page: Page, quality_url: str) -> str | None:
    res = resolve_archive_url(page, quality_url)
    if not res:
        return None
    return res[0]["driveseed_url"]
