"""One visible Chromium per site, with a saved login and human-like pacing."""

import asyncio
import logging
import random
import time

from playwright.async_api import BrowserContext, Page, async_playwright

from .config import DATA_DIR, load_config

log = logging.getLogger("job-agent")


class NotLoggedIn(Exception):
    def __init__(self, site: str):
        super().__init__(f"Not logged in to {site}. Run the login tool (or `python cli.py login {site}`) first.")


class Browsers:
    def __init__(self, headless: bool | None = None):
        cfg = load_config()
        self.headless = cfg["browser"]["headless"] if headless is None else headless
        self.min_delay = float(cfg["limits"]["min_delay_seconds"])
        self.max_delay = float(cfg["limits"]["max_delay_seconds"])
        self._pw = None
        self._ctx: dict[str, BrowserContext] = {}
        self._last: dict[str, float] = {}

    async def context(self, site: str) -> BrowserContext:
        if site not in self._ctx:
            if self._pw is None:
                self._pw = await async_playwright().start()
            profile = DATA_DIR / "browser" / site
            profile.mkdir(parents=True, exist_ok=True)
            self._ctx[site] = await self._pw.chromium.launch_persistent_context(
                user_data_dir=str(profile),
                headless=self.headless,
                viewport={"width": 1366, "height": 850},
                locale="en-IN",
                timezone_id="Asia/Kolkata",
                args=["--disable-blink-features=AutomationControlled"],
            )
        return self._ctx[site]

    async def new_page(self, site: str) -> Page:
        try:
            return await (await self.context(site)).new_page()
        except Exception:
            # the user closed the browser window - start a fresh one
            self._ctx.pop(site, None)
            return await (await self.context(site)).new_page()

    async def throttle(self, site: str):
        """Keep a random 8-20 s (configurable) gap between page loads on a site."""
        gap = random.uniform(self.min_delay, self.max_delay)
        last = self._last.get(site)
        if last is not None:
            wait = gap - (time.monotonic() - last)
            if wait > 0:
                await asyncio.sleep(wait)
        self._last[site] = time.monotonic()

    async def goto(self, page: Page, site: str, url: str):
        await self.throttle(site)
        log.info("GET %s", url)
        await page.goto(url, wait_until="domcontentloaded", timeout=60000)
        await page.wait_for_timeout(random.randint(2500, 4500))

    async def close(self):
        for ctx in self._ctx.values():
            try:
                await ctx.close()
            except Exception:
                pass
        self._ctx.clear()
        if self._pw:
            await self._pw.stop()
            self._pw = None


async def first_text(scope, selectors: list[str], first_line: bool = True) -> str:
    """Text of the first selector that matches something non-empty."""
    for sel in selectors:
        loc = scope.locator(sel).first
        try:
            if await loc.count():
                text = (await loc.inner_text()).strip()
                if text:
                    return text.split("\n")[0].strip() if first_line else text
        except Exception:
            continue
    return ""


async def wait_for_login(page: Page, is_logged_in, wait_seconds: int) -> bool:
    for _ in range(max(1, wait_seconds // 3)):
        await page.wait_for_timeout(3000)
        if is_logged_in(page.url):
            return True
    return False
