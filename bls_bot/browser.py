"""One Chromium instance, one isolated browser context per account.

Plain Playwright Chromium - no anti-detection forks, patches, or stealth
injection. If BLS flags a session, the intended behaviour is backoff plus a
human alert (see poller.py), not evasion. That is a deliberate scope
decision; see README "Scope line".
"""

from __future__ import annotations

import logging
from pathlib import Path

from playwright.async_api import Browser, BrowserContext

log = logging.getLogger(__name__)


async def launch_browser(pw, headless: bool = True) -> Browser:
    return await pw.chromium.launch(headless=headless)


async def open_account_context(browser: Browser, storage_state: Path | None) -> BrowserContext:
    """New isolated context; reuses the saved session when one exists."""
    kwargs = {}
    if storage_state and Path(storage_state).exists():
        kwargs["storage_state"] = str(storage_state)
    return await browser.new_context(**kwargs)
