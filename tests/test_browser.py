import pytest
import sys
sys.path.insert(0, ".")
from playwright.async_api import async_playwright

@pytest.mark.asyncio
async def test_playwright_chromium():
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True, args=["--no-sandbox"])
        context = await browser.new_context(viewport={"width":1280,"height":800})
        page = await context.new_page()
        await page.set_content("<html><body><h1>Hello</h1><span class='price'>£3.25</span></body></html>")
        text = await page.evaluate("() => document.body.innerText")
        assert "Hello" in text
        html = await page.content()
        assert "price" in html.lower()
        # screenshot
        path = "/tmp/test_screenshot.png"
        await page.screenshot(path=path)
        import os
        assert os.path.exists(path)
        os.remove(path)
        await browser.close()
