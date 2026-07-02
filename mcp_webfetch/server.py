"""MCP server providing web page fetching tools.

Tool 1: fetch_page - HTTP fetch with a realistic browser User-Agent (bypasses
         bot-blocking that Claude's built-in WebFetch often hits).
Tool 2: fetch_dynamic_page - Playwright-based fetch for JS-rendered pages.
"""

from __future__ import annotations

import asyncio
import logging
import sys
from urllib.parse import urlparse, urlunparse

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

# Public DNS-over-HTTPS resolvers, tried in order when the local resolver fails.
DOH_PROVIDERS = (
    "https://1.1.1.1/dns-query",  # Cloudflare
    "https://8.8.8.8/dns-query",  # Google
)

# Substrings that identify a name-resolution failure across httpx and Chromium.
_DNS_ERR_MARKERS = (
    "err_name_not_resolved",
    "name or service not known",
    "temporary failure in name resolution",
    "nodename nor servname",
    "getaddrinfo",
    "failed to resolve",
)


# ---------------------------------------------------------------------------
# Shared helpers: DNS fallback + Playwright self-heal
# ---------------------------------------------------------------------------


def _is_dns_failure(exc: Exception) -> bool:
    """True if the exception looks like the local resolver couldn't find a name."""
    text = f"{type(exc).__name__}: {exc}".lower()
    return any(marker in text for marker in _DNS_ERR_MARKERS)


async def _resolve_via_doh(host: str) -> str | None:
    """Resolve *host* to an IP via public DoH resolvers (1.1.1.1, then 8.8.8.8).

    Prefers IPv4 (A) records from either resolver before falling back to IPv6
    (AAAA). Returns the first address found, or None if none resolve it.
    """
    async with httpx.AsyncClient(timeout=8.0) as client:
        for rname, rtype in (("A", 1), ("AAAA", 28)):
            for base in DOH_PROVIDERS:
                try:
                    resp = await client.get(
                        base,
                        params={"name": host, "type": rname},
                        headers={"accept": "application/dns-json"},
                    )
                    data = resp.json()
                except Exception:
                    continue
                if data.get("Status") != 0:  # 0 == NOERROR
                    continue
                for answer in data.get("Answer", []):
                    if answer.get("type") == rtype and answer.get("data"):
                        logger.info("DoH resolved %s -> %s via %s", host, answer["data"], base)
                        return answer["data"]
    return None


async def _install_browser() -> None:
    """Install the Chromium build matching THIS playwright version.

    Because it runs the playwright shipped in the current environment, the
    downloaded browser revision always matches what Playwright expects — this
    is what stops the 'Executable doesn't exist at .../chromium-XXXX' breakage
    from recurring after a playwright version bump.
    """
    proc = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "playwright", "install",
        "chromium-headless-shell", "chromium",
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE,
    )
    _, err = await proc.communicate()
    if proc.returncode != 0:
        raise RuntimeError(
            "Playwright browser auto-install failed: "
            + err.decode(errors="replace")[:800]
        )


async def _launch_chromium(p, host_map: dict[str, str] | None = None):
    """Launch headless Chromium, self-healing a missing browser build.

    host_map, if given, forces DNS via Chromium's --host-resolver-rules so a
    name the local resolver can't find is reached through a DoH-resolved IP.
    """
    args: list[str] = []
    if host_map:
        rules = ",".join(f"MAP {h} {ip}" for h, ip in host_map.items())
        args.append(f"--host-resolver-rules={rules}")
    try:
        return await p.chromium.launch(headless=True, args=args)
    except Exception as exc:
        msg = str(exc)
        if "Executable doesn't exist" in msg or "playwright install" in msg:
            logger.warning("Chromium missing; auto-installing matching build...")
            await _install_browser()
            return await p.chromium.launch(headless=True, args=args)
        raise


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
        try:
            resp = await client.get(url, headers=merged_headers)
        except httpx.ConnectError as exc:
            # Local resolver failed — retry through a public DoH-resolved IP,
            # keeping the original Host header and TLS SNI so vhosts and certs
            # still validate against the real domain.
            parsed = urlparse(url)
            host = parsed.hostname
            ip = await _resolve_via_doh(host) if _is_dns_failure(exc) and host else None
            if not ip:
                raise
            netloc = f"[{ip}]" if ":" in ip else ip
            if parsed.port:
                netloc += f":{parsed.port}"
            ip_url = urlunparse(parsed._replace(netloc=netloc))
            resp = await client.get(
                ip_url,
                headers={**merged_headers, "Host": host},
                extensions={"sni_hostname": host},
            )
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

    async def _open_page(browser):
        context = await browser.new_context(
            user_agent=CHROME_UA,
            viewport={"width": 1920, "height": 1080},
            locale="en-US",
        )
        return await context.new_page()

    async with async_playwright() as p:
        browser = await _launch_chromium(p)
        page = await _open_page(browser)

        try:
            try:
                await page.goto(url, wait_until="domcontentloaded", timeout=30_000)
            except Exception as exc:
                # Name didn't resolve locally — resolve via DoH (1.1.1.1 / 8.8.8.8)
                # and relaunch Chromium forcing that IP via --host-resolver-rules.
                host = urlparse(url).hostname
                ip = await _resolve_via_doh(host) if _is_dns_failure(exc) and host else None
                if not ip:
                    raise
                await browser.close()
                browser = await _launch_chromium(p, {host: ip})
                page = await _open_page(browser)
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
