"""Browser management: CDP connection to real Chrome, or fallback Playwright launch.

The bot prefers connecting to a running Chrome via CDP (remote debugging port).
This bypasses Cloudflare's TLS fingerprinting because all HTTP requests go through
Chrome's real network stack. Fall back to Playwright launch if CDP isn't available.

CDP mode: user starts Chrome with --remote-debugging-port=9222
Fallback: Playwright launches its own Chrome (may be blocked by Cloudflare)
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

from playwright.async_api import Browser, BrowserContext, Playwright

log = logging.getLogger(__name__)

CDP_URL = "http://localhost:9222"


async def connect_cdp(pw: Playwright) -> Browser | None:
    """Try to connect to a running Chrome via CDP. Returns None if unavailable."""
    try:
        browser = await pw.chromium.connect_over_cdp(CDP_URL, timeout=5000)
        log.info("browser: connected to Chrome via CDP at %s", CDP_URL)
        return browser
    except Exception as exc:
        log.debug("browser: CDP connection failed (%s), will launch standalone", exc)
        return None


async def launch_browser(
    pw: Playwright, headless: bool = True, channel: str = ""
) -> Browser:
    """Launch Chromium (default) or a real installed browser via `channel`.

    channel=""        -> Playwright's bundled Chromium
    channel="chrome"  -> real Google Chrome (must be installed)
    channel="msedge"  -> real Microsoft Edge (must be installed)
    """
    kwargs: dict = {"headless": headless}
    if channel:
        kwargs["channel"] = channel
        log.info("browser: launching via channel=%r (real browser)", channel)
    else:
        log.debug("browser: launching bundled Chromium")
    return await pw.chromium.launch(**kwargs)


async def get_browser(
    pw: Playwright, headless: bool = True, channel: str = ""
) -> tuple[Browser, bool]:
    """Get a browser: prefer CDP, fallback to launch. Returns (browser, is_cdp)."""
    browser = await connect_cdp(pw)
    if browser is not None:
        return browser, True
    browser = await launch_browser(pw, headless=headless, channel=channel)
    return browser, False


async def open_account_context(
    browser: Browser,
    storage_state: Path | None,
    stealth: bool = False,
    is_cdp: bool = False,
) -> BrowserContext:
    """New isolated context; reuses the saved session when one exists.

    When is_cdp=True, uses the existing default context (the user's Chrome session)
    instead of creating a new isolated context. This preserves the browser's
    established identity with Cloudflare.

    When stealth=True, registers a listener that applies playwright-stealth
    patches to every page opened in this context before its first navigation.
    """
    if is_cdp:
        log.info("browser: CDP mode - creating isolated context (uses browser's TLS stack)")

    kwargs: dict = {}
    if storage_state and Path(storage_state).exists():
        kwargs["storage_state"] = str(storage_state)

    context = await browser.new_context(**kwargs)

    # Always hide navigator.webdriver — Playwright may set it even in CDP mode
    await context.add_init_script("""
        Object.defineProperty(navigator, 'webdriver', {get: () => undefined});
        if (window.chrome) {
            window.chrome.runtime = window.chrome.runtime || {};
        }
    """)

    if stealth and not is_cdp:
        try:
            from playwright_stealth import Stealth  # type: ignore[import]

            _stealth = Stealth()

            def _on_page(page) -> None:
                asyncio.ensure_future(_stealth.apply_stealth_async(page))

            context.on("page", _on_page)
            log.info("browser: playwright-stealth v2 hooked on this context")
        except ImportError:
            log.warning(
                "stealth=true in config but playwright-stealth is not installed; "
                "run: pip install playwright-stealth"
            )
    elif stealth and is_cdp:
        log.info("browser: skipping stealth patches in CDP mode (real browser fingerprint)")

    return context
