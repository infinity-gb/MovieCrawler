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


def _get_json(api_url: str, params: dict) -> tuple[bool, dict | None, str | None]:
    try:
        r = requests.get(api_url, params=params, timeout=20)
        r.raise_for_status()
        return True, r.json(), None
    except requests.RequestException as exc:
        return False, None, str(exc)
    except ValueError as exc:
        return False, None, f"invalid JSON response: {exc}"


def _parse_shrtfly(data: dict) -> tuple[str | None, str | None]:
    status = str(data.get("status", "")).lower()
    result = data.get("result")
    if status == "error":
        return None, str(result) if isinstance(result, str) else str(data.get("message") or "api error")
    if isinstance(result, dict):
        short = result.get("shorten_url") or result.get("shortened_url")
        if short:
            return str(short), None
        return None, "shorten_url missing in response"
    if isinstance(result, str) and result.startswith("http"):
        return result, None
    return None, "unexpected ShrtFly response"


def _parse_shrinkearn(data: dict) -> tuple[str | None, str | None]:
    status = str(data.get("status", "")).lower()
    if status == "error":
        return None, str(data.get("message") or data.get("result") or "api error")
    short = data.get("shortenedUrl") or data.get("shortened_url") or data.get("short_url")
    if short:
        return str(short), None
    return None, "shortenedUrl missing in response"


def shorten(
    url: str,
    provider: str = "auto",
    alias: str | None = None,
    ad_type: int | None = None,
) -> ShortenResult:
    """
    Shorten a URL via ShrtFly or ShrinkEarn using their GET APIs.
    Env vars:
      SHRTFLY_API_KEY / SHRINKME_API_KEY (or SHRINKEARN_API_KEY)
      SHRTFLY_API_URL / SHRINKME_API_URL
    """
    provider = (provider or "auto").lower()

    shrtfly_key = (os.getenv("SHRTFLY_API_KEY") or "").strip()
    shrink_key = (
        os.getenv("SHRINKME_API_KEY")
        or os.getenv("SHRINKEARN_API_KEY")
        or ""
    ).strip()

    if provider == "auto":
        if shrtfly_key:
            provider = "shrtfly"
        elif shrink_key:
            provider = "shrinkearn"
        else:
            logger.warning("No shortener API key configured")
            return ShortenResult("none", url, url, False, "no api key configured")

    if provider == "shrtfly":
        if not shrtfly_key:
            return ShortenResult("shrtfly", url, url, False, "SHRTFLY_API_KEY not set")
        api_url = os.getenv("SHRTFLY_API_URL", "https://shrtfly.com/api")
        params = {"api": shrtfly_key, "url": url, "format": "json"}
        if alias:
            params["alias"] = alias
        if ad_type in (1, 2):
            params["type"] = ad_type

        ok, data, err = _get_json(api_url, params)
        if not ok or data is None:
            logger.warning("ShrtFly request failed: %s", err)
            return ShortenResult("shrtfly", url, url, False, err)

        short, perr = _parse_shrtfly(data)
        if short:
            logger.info("Shortened (shrtfly): %s -> %s", url[:80], short)
            return ShortenResult("shrtfly", url, short, True)
        logger.warning("ShrtFly failed: %s", perr)
        return ShortenResult("shrtfly", url, url, False, perr)

    if provider == "shrinkearn":
        if not shrink_key:
            return ShortenResult("shrinkearn", url, url, False, "SHRINKME/SHRINKEARN API key not set")
        api_url = os.getenv("SHRINKME_API_URL", "https://shrinkearn.com/api")
        params = {"api": shrink_key, "url": url, "format": "json"}
        if alias:
            params["alias"] = alias

        ok, data, err = _get_json(api_url, params)
        if not ok or data is None:
            logger.warning("ShrinkEarn request failed: %s", err)
            return ShortenResult("shrinkearn", url, url, False, err)

        short, perr = _parse_shrinkearn(data)
        if short:
            logger.info("Shortened (shrinkearn): %s -> %s", url[:80], short)
            return ShortenResult("shrinkearn", url, short, True)
        logger.warning("ShrinkEarn failed: %s", perr)
        return ShortenResult("shrinkearn", url, url, False, perr)

    return ShortenResult(provider, url, url, False, f"unknown provider: {provider}")
