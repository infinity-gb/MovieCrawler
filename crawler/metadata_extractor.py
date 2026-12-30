from __future__ import annotations

import re
from dataclasses import dataclass, asdict

from playwright.sync_api import Page, Error as PlaywrightError

from utils.logger import get_logger

logger = get_logger("crawler.metadata")

QUALITY_TOKENS = ("2160p", "1080p", "720p", "480p", "4K", "4k")
LANGUAGE_TOKENS = (
    "English", "Hindi", "Tamil", "Telugu", "Malayalam", "Kannada",
    "Punjabi", "Bengali", "Marathi", "Gujarati",
    "Dual Audio", "Multi Audio", "ESubs",
)


@dataclass
class DriveseedMetadata:
    file_name: str | None
    format: str | None
    size: str | None
    quality: str | None
    language: str | None


def parse_quality_language(file_name: str | None) -> tuple[str | None, str | None]:
    if not file_name:
        return None, None
    low = file_name.lower()
    quality = None
    for q in QUALITY_TOKENS:
        if q.lower() in low:
            quality = q
            break
    langs = []
    for lang in LANGUAGE_TOKENS:
        if lang.lower() in low:
            langs.append(lang)
    language = ", ".join(langs) if langs else None
    return quality, language


def parse_series_info(title: str | None) -> tuple[bool, int | None, str | None]:
    if not title:
        return False, None, None
    m = re.search(r'Season\s*(\d+)\s*[-\u2013\u2014]\s*(\d+)', title, re.I)
    if m:
        start, end = int(m.group(1)), int(m.group(2))
        return True, end, f"Season {start}-{end}"
    m = re.search(r'Season\s*(\d+)', title, re.I)
    if m:
        n = int(m.group(1))
        return True, n, f"Season {n}"
    if 'season' in (title or '').lower():
        return True, 1, "Season 1"
    return False, None, None


def extract_season_from_episode(episode: str | None, file_name: str | None) -> int | None:
    for text in (episode, file_name):
        if not text:
            continue
        m = re.search(r'S(\d+)E\d+', text, re.I)
        if m:
            return int(m.group(1))
        m = re.search(r'Season\s*(\d+)', text, re.I)
        if m:
            return int(m.group(1))
        m = re.search(r'\bS(\d{1,2})\b', text, re.I)
        if m:
            return int(m.group(1))
    return None


def extract_driveseed_metadata(page: Page) -> DriveseedMetadata:
    if page.is_closed():
        return DriveseedMetadata(None, None, None, None, None)

    is_list = False
    try:
        is_list = "/list/" in page.url.lower()
    except PlaywrightError:
        pass

    text = ""
    max_loops = 6 if is_list else 20
    for _ in range(max_loops):
        if page.is_closed():
            break
        try:
            text = page.inner_text("body")
        except PlaywrightError:
            text = ""
        if re.search(r"Name\s*:", text, re.I):
            break
        if is_list and text.strip():
            break
        try:
            page.wait_for_timeout(500)
        except PlaywrightError:
            break

    name_m = re.search(r"Name\s*:\s*([^\n\r]+)", text, re.I)
    fmt_m = re.search(r"Format\s*:\s*(\S+)", text, re.I)
    size_m = re.search(r"Size\s*:\s*([^\n\r]+)", text, re.I)

    file_name = name_m.group(1).strip() if name_m else None
    file_format = fmt_m.group(1).strip() if fmt_m else None
    file_size = size_m.group(1).strip() if size_m else None

    if not file_name and is_list:
        try:
            t = page.title()
            if t:
                file_name = t.split(" - ")[0].strip()
        except PlaywrightError:
            pass

    quality, language = parse_quality_language(file_name or text[:500])
    meta = DriveseedMetadata(
        file_name=file_name,
        format=file_format,
        size=file_size,
        quality=quality,
        language=language,
    )
    logger.info("Driveseed metadata: %s", asdict(meta))
    return meta
