"""Browser inspection helpers used by tests and potentially agent tools."""
from playwright.async_api import Page
import tempfile
import os

async def get_html(page: Page) -> str:
    return await page.content()

async def get_text(page: Page) -> str:
    return await page.evaluate("() => document.body.innerText")

async def get_dom(page: Page, selector: str = "body") -> str:
    try:
        el = await page.query_selector(selector)
        if el:
            return await el.inner_html()
        return ""
    except Exception as e:
        return f"error: {e}"

async def take_screenshot(page: Page) -> str:
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".png")
    tmp.close()
    await page.screenshot(path=tmp.name, full_page=False)
    return tmp.name

async def current_url(page: Page) -> str:
    return page.url

async def navigate(page: Page, url: str, timeout: int = 30000):
    # Validate domain before navigation handled at higher level
    await page.goto(url, wait_until="domcontentloaded", timeout=timeout)
    # Handle cookie banners quickly: try to click common accept buttons
    for sel in ['button:has-text("Accept")', 'button:has-text("Accept all")', '#onetrust-accept-btn-handler', 'button:has-text("Accept cookies")']:
        try:
            btn = await page.query_selector(sel)
            if btn:
                await btn.click(timeout=1000)
                await page.wait_for_timeout(500)
                break
        except:
            pass

async def click(page: Page, selector: str):
    await page.click(selector, timeout=5000)

async def type_text(page: Page, selector: str, text: str):
    await page.fill(selector, text, timeout=5000)
