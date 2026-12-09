import asyncio
import tempfile
import os
from pathlib import Path
from typing import Optional
from playwright.async_api import async_playwright, Browser, BrowserContext, Page

class BrowserManager:
    """Owns the browser processes. Chromium is the default; Firefox is used for retailers
    whose edge (Akamai) rejects Chromium's fingerprint from this network."""

    def __init__(self):
        self._playwright = None
        self._browser: Optional[Browser] = None
        self._firefox: Optional[Browser] = None

    async def launch(self):
        if self._browser:
            return
        self._playwright = await async_playwright().start()
        self._browser = await self._playwright.chromium.launch(
            headless=True,
            args=[
                "--no-sandbox", "--disable-setuid-sandbox", "--disable-dev-shm-usage", "--disable-gpu",
                "--disable-blink-features=AutomationControlled",
                "--disable-infobars",
                "--window-size=1920,1080",
                "--start-maximized",
            ]
        )

    async def launch_firefox(self):
        if self._firefox:
            return
        if not self._playwright:
            self._playwright = await async_playwright().start()
        self._firefox = await self._playwright.firefox.launch(headless=True)

    async def close(self):
        if self._browser:
            await self._browser.close()
            self._browser = None
        if self._firefox:
            await self._firefox.close()
            self._firefox = None
        if self._playwright:
            await self._playwright.stop()
            self._playwright = None

    async def new_context(self, engine: str = "chromium") -> BrowserContext:
        if engine == "firefox":
            await self.launch_firefox()
            context = await self._firefox.new_context(
                viewport={"width": 1920, "height": 1080},
                locale="en-GB",
                timezone_id="Europe/London",
                ignore_https_errors=False,
                extra_http_headers={
                    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
                    "Accept-Language": "en-GB,en;q=0.9",
                },
            )
            return context

        if not self._browser:
            await self.launch()
        context = await self._browser.new_context(
            viewport={"width": 1920, "height": 1080},
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
            locale="en-GB",
            timezone_id="Europe/London",
            ignore_https_errors=False,
            extra_http_headers={
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
                "Accept-Language": "en-GB,en;q=0.9",
                "Cache-Control": "no-cache",
                "Pragma": "no-cache",
            }
        )
        await context.add_init_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined}); window.chrome = { runtime: {} }; Object.defineProperty(navigator, 'languages', {get: () => ['en-GB','en']}); Object.defineProperty(navigator, 'plugins', {get: () => [1,2,3,4,5]});")
        return context

    async def health_check(self) -> tuple[bool, str]:
        try:
            await self.launch()
            context = await self.new_context()
            page = await context.new_page()
            await page.goto("about:blank", timeout=5000)
            await page.close()
            await context.close()
            return True, "ok"
        except Exception as e:
            return False, str(e)

# Singleton
_manager = BrowserManager()

def get_manager() -> BrowserManager:
    return _manager
