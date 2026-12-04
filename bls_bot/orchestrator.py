"""Run one poller task per account; supervise until SIGINT/SIGTERM."""

from __future__ import annotations

import asyncio
import logging
import signal
import time
from pathlib import Path

from playwright.async_api import async_playwright

from .browser import get_browser, launch_browser
from .config import Config
from .notifier import TelegramNotifier
from .poller import poll_account

log = logging.getLogger(__name__)


def heartbeat_text(tasks: list[asyncio.Task], uptime_hours: float) -> str:
    """Heartbeat message reporting how many account tasks are actually alive."""
    dead = [t.get_name().removeprefix("poll:") for t in tasks if t.done()]
    msg = (
        f"heartbeat: bls-bot alive - {len(tasks) - len(dead)}/{len(tasks)} account task(s) "
        f"running, uptime {uptime_hours:.1f}h"
    )
    if dead:
        msg += f" - STOPPED: {', '.join(dead)} (restart the service)"
    return msg


async def _heartbeat(notifier: TelegramNotifier, cfg: Config, tasks: list[asyncio.Task]) -> None:
    """Periodic 'still alive' Telegram ping so silence is never ambiguous."""
    hours = cfg.settings.heartbeat_hours
    if hours <= 0:
        return
    started = time.monotonic()
    while True:
        await asyncio.sleep(hours * 3600)
        await notifier.send(heartbeat_text(tasks, (time.monotonic() - started) / 3600), urgent=False)


def watch_task(
    task: asyncio.Task, notifier: TelegramNotifier, stop: asyncio.Event, pending: set
) -> None:
    """Alert once if an account task ends on its own (it should only end on shutdown).

    poll_account handles fetch/login errors itself; reaching this means an
    unexpected bug (e.g. disk full while saving state). Fail loud instead of
    letting the heartbeat keep reporting a dead account as alive.
    """

    def _done(t: asyncio.Task) -> None:
        if stop.is_set() or t.cancelled():
            return
        exc = t.exception()
        log.error("%s stopped unexpectedly: %r", t.get_name(), exc)
        alert = asyncio.get_running_loop().create_task(
            notifier.send(
                f"[{t.get_name().removeprefix('poll:')}] monitor task STOPPED unexpectedly "
                f"({exc!r}) - other accounts keep running; restart the service."
            )
        )
        pending.add(alert)  # keep a reference until sent
        alert.add_done_callback(pending.discard)

    task.add_done_callback(_done)


async def run(cfg: Config, state_root: Path) -> None:
    state_root.mkdir(parents=True, exist_ok=True)
    notifier = TelegramNotifier(
        cfg.telegram.bot_token, cfg.telegram.chat_id, cfg.telegram.status_chat_id
    )
    stop = asyncio.Event()

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:
            pass  # signal handlers unsupported on this platform (e.g. Windows)

    async with async_playwright() as pw:
        browser, is_cdp = await get_browser(
            pw, headless=cfg.settings.headless, channel=cfg.settings.browser_channel
        )
        if is_cdp:
            log.info("Connected to your real Chrome via CDP — Cloudflare bypass active")
        tasks = [
            asyncio.create_task(
                poll_account(cfg, acc, browser, notifier, stop, state_root, is_cdp=is_cdp),
                name=f"poll:{acc.name}",
            )
            for acc in cfg.accounts
        ]
        pending_alerts: set = set()
        for t in tasks:
            watch_task(t, notifier, stop, pending_alerts)
        hb_task = asyncio.create_task(_heartbeat(notifier, cfg, tasks), name="heartbeat")
        mode = "alert + AUTO-BOOK" if cfg.booking.enabled else "alert-only"
        await notifier.send(
            f"bls-bot started - {len(cfg.accounts)} account(s), mode: {mode}.",
            urgent=False,
        )
        log.info("running %d account task(s); Ctrl+C / SIGTERM to stop", len(tasks))
        await stop.wait()
        log.info("shutdown requested - cancelling tasks...")
        hb_task.cancel()
        for t in tasks:
            t.cancel()
        await asyncio.gather(hb_task, *tasks, return_exceptions=True)
        await browser.close()
    log.info("stopped cleanly")
