from __future__ import annotations

import random
import time

from playwright.sync_api import Page, Error as PlaywrightError

from utils.logger import get_logger

logger = get_logger("crawler.human")


def human_delay(min_sec: float = 2.0, max_sec: float = 6.0) -> None:
    """Sleep a random human-like duration."""
    delay = random.uniform(min_sec, max_sec)
    logger.debug("Human delay: %.2fs", delay)
    time.sleep(delay)


def human_scroll(page: Page, max_steps: int = 40) -> None:
    """Scroll the page in small human-like increments with random pauses."""
    if page.is_closed():
        return
    try:
        height = page.evaluate("document.body ? document.body.scrollHeight : 0")
    except PlaywrightError:
        return

    y = 0
    while y < height and max_steps > 0:
        if page.is_closed():
            return
        step = random.randint(250, 700)
        y += step
        try:
            page.evaluate("(y) => window.scrollTo(0, y)", y)
            page.wait_for_timeout(random.randint(300, 900))
        except PlaywrightError:
            break
        max_steps -= 1

    if not page.is_closed():
        try:
            page.evaluate("window.scrollTo(0, 0)")
            page.wait_for_timeout(random.randint(200, 500))
        except PlaywrightError:
            pass


def human_mouse_move(page: Page, steps: int = 8) -> None:
    """Move the mouse along a rough path to generate pointer events."""
    if page.is_closed():
        return
    try:
        vp = page.viewport_size or {"width": 1280, "height": 800}
        x = random.randint(100, vp["width"] - 100)
        y = random.randint(100, vp["height"] - 100)
        for _ in range(steps):
            x += random.randint(-80, 80)
            y += random.randint(-80, 80)
            x = max(0, min(vp["width"], x))
            y = max(0, min(vp["height"], y))
            page.mouse.move(x, y)
            page.wait_for_timeout(random.randint(40, 150))
    except PlaywrightError:
        pass


def human_click(page: Page, locator) -> bool:
    """Move mouse near the element, pause, then click."""
    if page.is_closed():
        return False
    try:
        box = locator.bounding_box()
        if box:
            page.mouse.move(
                box["x"] + box["width"] / 2 + random.randint(-10, 10),
                box["y"] + box["height"] / 2 + random.randint(-10, 10),
            )
            page.wait_for_timeout(random.randint(150, 600))
        locator.click()
        return True
    except PlaywrightError:
        return False
