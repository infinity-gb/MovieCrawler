from __future__ import annotations

import random
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import (
    Browser,
    BrowserContext,
    Page,
    Route,
    sync_playwright,
    Error as PlaywrightError,
)

from config.settings import PROJECT_ROOT, settings
from utils.logger import get_logger

logger = get_logger("crawler.browser")

AD_DOMAINS = (
    "doubleclick.net", "googlesyndication.com", "adservice.google.com",
    "google-analytics.com", "googletagmanager.com", "popads.net",
    "propellerads.com", "onclickads.net", "adcash.com", "exoclick.com",
    "juicyads.com", "mgid.com", "taboola.com", "outbrain.com", "zedo.com",
    "revcontent.com", "cloudflareinsights.com", "popcash.net", "adsterra.com",
)

USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
]

VIEWPORTS = [
    {"width": 1366, "height": 768},
    {"width": 1440, "height": 900},
    {"width": 1536, "height": 864},
    {"width": 1920, "height": 1080},
]

LOCALES = ["en-US", "en-GB", "en-CA"]
TIMEZONES = ["America/New_York", "Europe/London", "Asia/Kolkata", "Europe/Berlin"]

STEALTH_JS = """
Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
Object.defineProperty(navigator, 'plugins', {
    get: () => [1, 2, 3, 4, 5],
});
Object.defineProperty(navigator, 'languages', {
    get: () => ['en-US', 'en'],
});
window.chrome = { runtime: {} };
const originalQuery = window.navigator.permissions && window.navigator.permissions.query;
if (originalQuery) {
    window.navigator.permissions.query = (parameters) => (
        parameters.name === 'notifications'
            ? Promise.resolve({ state: Notification.permission })
            : originalQuery(parameters)
    );
}
"""


def _load_proxies() -> list[dict]:
    proxies: list[dict] = []
    if settings.proxy_url:
        proxies.append(_parse_proxy(settings.proxy_url))
    if settings.proxies_file:
        path = Path(settings.proxies_file)
        if not path.is_absolute():
            path = PROJECT_ROOT / path
        if path.exists():
            for line in path.read_text().splitlines():
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                proxies.append(_parse_proxy(line))
    return [p for p in proxies if p]


def _parse_proxy(url: str) -> dict:
    p = urlparse(url)
    proxy = {"server": f"{p.scheme}://{p.hostname}:{p.port}" if p.port else f"{p.scheme}://{p.hostname}"}
    if p.username:
        proxy["username"] = p.username
    if p.password:
        proxy["password"] = p.password
    return proxy


class BrowserManager:
    def __init__(self) -> None:
        self._playwright = None
        self.browser: Browser | None = None
        self.context: BrowserContext | None = None
        self._proxies = _load_proxies()
        self._proxy_index = 0

    def is_alive(self) -> bool:
        try:
            if self.browser is None or self.context is None:
                return False
            if not self.browser.is_connected():
                return False
            # Probe context: if it is dead, accessing pages raises
            _ = self.context.pages
            return True
        except Exception:
            return False

    def restart(self) -> None:
        logger.warning("Restarting browser and context")
        self.close()
        self.start()

    def _next_proxy(self) -> dict | None:
        if not self._proxies:
            return None
        proxy = self._proxies[self._proxy_index % len(self._proxies)]
        self._proxy_index += 1
        logger.info("Using proxy: %s", proxy.get("server"))
        return proxy

    def start(self) -> None:
        if self.browser is not None and self.is_alive():
            return
        self.close()

        self._playwright = sync_playwright().start()
        self.browser = self._playwright.chromium.launch(
            headless=settings.headless,
            args=[
                "--disable-blink-features=AutomationControlled",
                "--disable-dev-shm-usage",
                "--disable-features=IsolateOrigins,site-per-process",
            ],
        )

        context_kwargs: dict = {
            "viewport": random.choice(VIEWPORTS),
            "user_agent": random.choice(USER_AGENTS),
            "locale": random.choice(LOCALES),
            "timezone_id": random.choice(TIMEZONES),
        }

        proxy = self._next_proxy()
        if proxy:
            context_kwargs["proxy"] = proxy

        self.context = self.browser.new_context(**context_kwargs)

        if settings.stealth:
            try:
                self.context.add_init_script(STEALTH_JS)
            except PlaywrightError as exc:
                logger.warning("Could not add stealth init script: %s", exc)

        logger.info(
            "Browser started (headless=%s, viewport=%s, ua=%s, proxy=%s)",
            settings.headless,
            context_kwargs["viewport"],
            context_kwargs["user_agent"][:60],
            context_kwargs.get("proxy", {}).get("server") if proxy else None,
        )

    def _route_handler(self, route: Route) -> None:
        url = route.request.url.lower()
        if any(domain in url for domain in AD_DOMAINS):
            route.abort()
            return
        route.continue_()

    def new_page(self, block_ads: bool = True) -> Page:
        if not self.is_alive():
            logger.warning("Browser/context not alive; restarting browser")
            self.restart()

        try:
            page = self.context.new_page()
        except PlaywrightError as exc:
            logger.warning("context.new_page() failed (%s); restarting browser", exc)
            self.restart()
            page = self.context.new_page()

        page.set_default_timeout(settings.playwright_timeout_ms)
        if block_ads:
            page.route("**/*", self._route_handler)
        return page

    def close(self) -> None:
        if self.context is not None:
            try:
                self.context.close()
            except PlaywrightError:
                pass
            self.context = None
        if self.browser is not None:
            try:
                self.browser.close()
            except PlaywrightError:
                pass
            self.browser = None
        if self._playwright is not None:
            try:
                self._playwright.stop()
            except PlaywrightError:
                pass
            self._playwright = None
        logger.info("Browser closed")

    def __enter__(self) -> "BrowserManager":
        self.start()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()
