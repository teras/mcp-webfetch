"""MCP server providing web page fetching tools.

Tool 1: fetch_page - HTTP fetch with a realistic browser User-Agent (bypasses
         bot-blocking that Claude's built-in WebFetch often hits).
Tool 2: fetch_dynamic_page - Playwright-based fetch for JS-rendered pages.
"""

from __future__ import annotations

import asyncio
import logging
import sys

import httpx
from mcp.server.fastmcp import FastMCP

logger = logging.getLogger(__name__)

mcp = FastMCP(
    "webfetch",
    instructions="Fetch web pages statically (httpx) or dynamically (Playwright/Chromium)",
)

# ---------------------------------------------------------------------------
# Shared constants
# ---------------------------------------------------------------------------

CHROME_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

DEFAULT_HEADERS = {
    "User-Agent": CHROME_UA,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Accept-Encoding": "gzip, deflate, br",
}

MAX_RESPONSE_CHARS = 200_000  # safety cap so we don't blow up context


# ---------------------------------------------------------------------------
# Tool 1: Static fetch
# ---------------------------------------------------------------------------


@mcp.tool()
async def fetch_page(
    url: str,
    headers: dict[str, str] | None = None,
    timeout: int = 30,
    max_chars: int = MAX_RESPONSE_CHARS,
) -> str:
    """Fetch a web page using HTTP (httpx) with a realistic Chrome User-Agent.

    Use this as a first attempt to fetch any web page. If this tool fails with
    a 403/blocked response, you MUST retry with fetch_dynamic_page which uses
    a real browser and can bypass bot-detection.

    Args:
        url: The URL to fetch.
        headers: Optional extra HTTP headers (merged with defaults).
        timeout: Request timeout in seconds (default 30).
        max_chars: Truncate response body after this many characters.
    """
    merged_headers = {**DEFAULT_HEADERS, **(headers or {})}

    async with httpx.AsyncClient(
        follow_redirects=True,
        timeout=httpx.Timeout(timeout),
        http2=True,
    ) as client:
        resp = await client.get(url, headers=merged_headers)
        resp.raise_for_status()

    body = resp.text
    truncated = len(body) > max_chars
    body = body[:max_chars]

    info = f"[HTTP {resp.status_code} | {len(body)} chars"
    if truncated:
        info += " (truncated)"
    info += f" | {resp.headers.get('content-type', 'unknown')}]"

    return f"{info}\n\n{body}"


# ---------------------------------------------------------------------------
# Tool 2: Dynamic fetch (Playwright)
# ---------------------------------------------------------------------------


@mcp.tool()
async def fetch_dynamic_page(
    url: str,
    wait_seconds: float = 3.0,
    wait_for_selector: str | None = None,
    extract_text: bool = False,
    max_chars: int = MAX_RESPONSE_CHARS,
) -> str:
    """Fetch a web page using a real headless Chromium browser (Playwright).

    Use this tool when:
    - fetch_page failed with 403, 429, or any bot-detection/blocking error
    - The page requires JavaScript rendering to show its content
    - A simple HTTP fetch returned empty or incomplete content

    This is slower than fetch_page but bypasses most bot-detection since it
    runs a full browser.

    Args:
        url: The URL to fetch.
        wait_seconds: Seconds to wait after initial load for JS to render (default 3).
        wait_for_selector: Optional CSS selector to wait for before capturing content.
        extract_text: If True, return only the visible text (innerText). Otherwise return full HTML.
        max_chars: Truncate response after this many characters.
    """
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        return "ERROR: playwright is not installed. Run: uv run playwright install chromium"

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        context = await browser.new_context(
            user_agent=CHROME_UA,
            viewport={"width": 1920, "height": 1080},
            locale="en-US",
        )
        page = await context.new_page()

        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=30_000)

            if wait_for_selector:
                await page.wait_for_selector(
                    wait_for_selector, timeout=int(wait_seconds * 1000)
                )
            else:
                await asyncio.sleep(wait_seconds)

            if extract_text:
                content = await page.inner_text("body")
            else:
                content = await page.content()
        finally:
            await browser.close()

    truncated = len(content) > max_chars
    content = content[:max_chars]

    info = f"[Playwright | {len(content)} chars"
    if truncated:
        info += " (truncated)"
    info += "]"

    return f"{info}\n\n{content}"


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def main():
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
