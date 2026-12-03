"""One browser instance, one isolated context per account.

Three anti-detection layers (all opt-in via config):

  Option 1 — stealth: true
    Injects playwright-stealth patches on every page via the context's "page"
    event. Hides the most common automation fingerprints (navigator.webdriver,
    missing plugins, Chromium-specific props, etc.).

  Option 2 — browser_channel: "chrome" (or "msedge")
    Launches your real installed Chrome/Edge instead of Playwright's bundled
    Chromium. Real Chrome has genuine GPU fingerprints, extensions list, and
    version strings that bundled Chromium lacks.

  Option 3 — bootstrap_session.py (manual first login)
    Log in by hand once in a headed browser; cookies are saved and reused by
    the monitor, which never triggers the login challenge again until the
    session expires. This is the most durable layer and works independently of
    Options 1 and 2 — but combine all three for the best result.

Set in config.yaml under `settings:`:
    stealth: true
    browser_channel: "chrome"   # "" = bundled Chromium (default)
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

from playwright.async_api import Browser, BrowserContext

log = logging.getLogger(__name__)


async def launch_browser(pw, headless: bool = True, channel: str = "") -> Browser:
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


async def open_account_context(
    browser: Browser,
    storage_state: Path | None,
    stealth: bool = False,
) -> BrowserContext:
    """New isolated context; reuses the saved session when one exists.

    When stealth=True, registers a listener that applies playwright-stealth
    patches to every page opened in this context before its first navigation.
    """
    kwargs: dict = {}
    if storage_state and Path(storage_state).exists():
        kwargs["storage_state"] = str(storage_state)

    context = await browser.new_context(**kwargs)

    if stealth:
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

    return context
