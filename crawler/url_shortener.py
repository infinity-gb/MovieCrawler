from __future__ import annotations

import os
from dataclasses import dataclass

import requests

from utils.logger import get_logger

logger = get_logger("crawler.shortener")


@dataclass
class ShortenResult:
    provider: str
    original_url: str
    short_url: str | None
    ok: bool
    error: str | None = None


def _post_generic(api_url: str, api_key: str, url: str) -> tuple[bool, str | None, str | None]:
    payload = {"api": api_key, "url": url}
    try:
        r = requests.post(api_url, data=payload, timeout=15)
        r.raise_for_status()
        data = r.json()
    except Exception as exc:
        return False, None, str(exc)

    if not isinstance(data, dict):
        return False, None, "unexpected response type"

    if str(data.get("status", "")).lower() in ("error", "fail", "failed"):
        return False, None, data.get("message") or "api error"

    short = (
        data.get("shortenedUrl")
        or data.get("short_url")
        or data.get("shortened_url")
        or data.get("url")
    )
    if short:
        return True, str(short), None
    return False, None, data.get("message") or "no short url in response"


def shorten(url: str, provider: str = "auto") -> ShortenResult:
    """Shorten a URL via ShrinkEarn or ShrtFly.

    Keys read from env: SHRINKME_API_KEY / SHRTFLY_API_KEY.
    If none is set, returns original url with ok=False (graceful).
    """
    provider = (provider or "auto").lower()

    providers = {
        "shrinkearn": (
            os.getenv("SHRINKME_API_URL", "https://shrinkearn.com/api"),
            os.getenv("SHRINKME_API_KEY", "").strip(),
        ),
        "shrtfly": (
            os.getenv("SHRTFLY_API_URL", "https://shrtfly.com/api"),
            os.getenv("SHRTFLY_API_KEY", "").strip(),
        ),
    }

    if provider == "auto":
        for name, (_, key) in providers.items():
            if key:
                provider = name
                break
        else:
            logger.warning("No URL shortener API key configured")
            return ShortenResult("none", url, url, False, "no api key configured")

    if provider not in providers:
        return ShortenResult(provider, url, url, False, f"unknown provider: {provider}")

    api_url, api_key = providers[provider]
    if not api_key:
        logger.warning("No API key configured for %s", provider)
        return ShortenResult(provider, url, url, False, "no api key configured")

    ok, short, err = _post_generic(api_url, api_key, url)
    if ok:
        logger.info("Shortened (%s): %s -> %s", provider, url[:80], short)
        return ShortenResult(provider, url, short, True)
    logger.warning("Shortening failed (%s): %s", provider, err)
    return ShortenResult(provider, url, url, False, err)
