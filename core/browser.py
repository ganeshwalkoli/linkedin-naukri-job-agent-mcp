"""One visible browser per site, with a saved login and human-like pacing.

Uses your installed Google Chrome (or Edge) rather than Playwright's test build:
sites trust it more, and login happens in plain Chrome with no automation at all,
so captchas like "I'm not a robot" work normally.
"""

import asyncio
import logging
import os
import platform
import random
import shutil
import subprocess
import time
from pathlib import Path

from playwright.async_api import BrowserContext, Page, async_playwright

from .config import DATA_DIR, load_config

log = logging.getLogger("job-agent")


class NotLoggedIn(Exception):
    def __init__(self, site: str):
        super().__init__(f"Not logged in to {site}. Run the login tool (or `python cli.py login {site}`) first.")


def _candidates(channel: str) -> list[str]:
    system = platform.system()
    if system == "Windows":
        roots = [os.environ.get(v, "") for v in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA")]
        rel = {"chrome": r"Google\Chrome\Application\chrome.exe",
               "msedge": r"Microsoft\Edge\Application\msedge.exe"}[channel]
        return [str(Path(r) / rel) for r in roots if r]
    if system == "Darwin":
        return {"chrome": ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"],
                "msedge": ["/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"]}[channel]
    names = {"chrome": ["google-chrome", "google-chrome-stable"], "msedge": ["microsoft-edge", "microsoft-edge-stable"]}
    return [p for n in names[channel] if (p := shutil.which(n))]


def resolve_browser(preferred: str = "chrome") -> tuple[str, str | None]:
    """Return (channel, executable). Tries the preferred browser, then Chrome, then Edge,
    then Playwright's bundled Chromium (channel 'chromium', no executable)."""
    order = [preferred] + [c for c in ("chrome", "msedge") if c != preferred]
    for channel in order:
        if channel not in ("chrome", "msedge"):
            continue
        for exe in _candidates(channel):
            if exe and Path(exe).exists():
                return channel, exe
    return "chromium", None


class Browsers:
    def __init__(self, headless: bool | None = None):
        cfg = load_config()
        self.channel, self.executable = resolve_browser(cfg["browser"].get("channel", "chrome"))
        self.headless = cfg["browser"]["headless"] if headless is None else headless
        self.min_delay = float(cfg["limits"]["min_delay_seconds"])
        self.max_delay = float(cfg["limits"]["max_delay_seconds"])
        self._pw = None
        self._ctx: dict[str, BrowserContext] = {}
        self._last: dict[str, float] = {}

    def profile_dir(self, site: str) -> Path:
        # one profile per site and browser, so Chrome and Edge never share (incompatible) data
        p = DATA_DIR / "browser" / f"{site}-{self.channel}"
        p.mkdir(parents=True, exist_ok=True)
        return p

    async def context(self, site: str) -> BrowserContext:
        if site not in self._ctx:
            if self._pw is None:
                self._pw = await async_playwright().start()
            self._ctx[site] = await self._pw.chromium.launch_persistent_context(
                user_data_dir=str(self.profile_dir(site)),
                channel=None if self.channel == "chromium" else self.channel,
                headless=self.headless,
                no_viewport=True,
                locale="en-IN",
                timezone_id="Asia/Kolkata",
                ignore_default_args=["--enable-automation"],
                args=["--disable-blink-features=AutomationControlled", "--start-maximized"],
            )
        return self._ctx[site]

    async def close_site(self, site: str):
        ctx = self._ctx.pop(site, None)
        if ctx:
            try:
                await ctx.close()
            except Exception:
                pass

    async def manual_login(self, site: str, url: str, wait_seconds: int = 600) -> bool:
        """Open the real browser (no automation) on the login page with this site's
        profile. Returns when the user closes that window. False if not possible."""
        if not self.executable:
            return False
        await self.close_site(site)   # the profile can only be open in one browser at a time
        args = [self.executable, f"--user-data-dir={self.profile_dir(site)}",
                "--no-first-run", "--no-default-browser-check", "--new-window"]
        # match the cookie encryption Playwright uses, so the saved login can be read back
        if platform.system() == "Darwin":
            args.append("--use-mock-keychain")
        elif platform.system() == "Linux":
            args.append("--password-store=basic")
        proc = subprocess.Popen(args + [url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(wait_seconds // 2):
            if proc.poll() is not None:
                return True
            await asyncio.sleep(2)
        proc.terminate()
        return True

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


async def save_debug(page: Page, name: str) -> str:
    """Save the page's HTML, a screenshot and its URL to ~/.job-agent/debug/ so a
    broken selector can be fixed. Returns the folder path."""
    d = DATA_DIR / "debug"
    d.mkdir(parents=True, exist_ok=True)
    try:
        (d / f"{name}.html").write_text(await page.content(), encoding="utf-8")
        (d / f"{name}.url.txt").write_text(page.url, encoding="utf-8")
        await page.screenshot(path=str(d / f"{name}.png"), full_page=False)
    except Exception as e:
        log.warning("could not save debug page: %s", e)
    return str(d)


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
