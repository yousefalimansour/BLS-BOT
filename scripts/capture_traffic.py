"""Recon helper (RECON-CHECKLIST step 4): record the portal's XHR/fetch traffic.

Run this script, log in by hand inside the opened window, and browse the
calendar / Manage / appointments pages. Every XHR/fetch response (all tabs)
is recorded; JSON bodies are previewed. When done, CLOSE THE BROWSER WINDOW
(works on every OS; Ctrl+C here also works on Linux/macOS): it writes
state/traffic-log-<timestamp>.json and prints the most likely slot-data
endpoints.

Purpose: document how the site delivers slot data so polling can be made
LIGHTER (one JSON call instead of rendering whole pages). Documentation,
not evasion.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import signal
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bls_bot.config import ConfigError, load_config  # noqa: E402

KEYWORD_HINTS = ("slot", "appoint", "calendar", "date", "avail", "book")


class TrafficRecorder:
    """Records XHR/fetch responses of a whole browser context.

    Bodies are read as each response arrives: once the page or browser is
    closed they can no longer be fetched (the old version read them after
    closing the browser, so json_preview was always missing).
    """

    def __init__(self) -> None:
        self.entries: list[dict] = []
        self._pending: set[asyncio.Task] = set()

    def attach(self, context) -> None:
        context.on("response", self._on_response)  # every tab/popup, not just the first

    def _on_response(self, resp) -> None:
        task = asyncio.get_running_loop().create_task(self._record(resp))
        self._pending.add(task)
        task.add_done_callback(self._pending.discard)

    async def _record(self, resp) -> None:
        try:
            req = resp.request
            if req.resource_type not in ("xhr", "fetch"):
                return
            entry = {
                "url": resp.url,
                "method": req.method,
                "status": resp.status,
                "content_type": (resp.headers or {}).get("content-type", ""),
            }
            self.entries.append(entry)
            if "json" in entry["content_type"]:
                entry["json_preview"] = json.dumps(await resp.json(), ensure_ascii=False)[:1500]
        except Exception:
            pass  # body unavailable (redirect, page navigated away) - keep the metadata

    async def drain(self, timeout: float = 10.0) -> None:
        if self._pending:
            await asyncio.wait(set(self._pending), timeout=timeout)


async def collect(cfg, start_url: str) -> list[dict]:
    from playwright.async_api import async_playwright

    recorder = TrafficRecorder()
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    try:
        loop.add_signal_handler(signal.SIGINT, stop.set)
        loop.add_signal_handler(signal.SIGTERM, stop.set)
    except NotImplementedError:
        pass  # Windows: no asyncio signal handlers - closing the browser window ends it

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=False)
        browser.on("disconnected", lambda _: stop.set())
        context = await browser.new_context()  # log in by hand inside this window
        recorder.attach(context)

        def _on_page_close(_page) -> None:
            if not context.pages:  # last tab closed = done
                stop.set()

        context.on("page", lambda p: p.on("close", _on_page_close))
        page = await context.new_page()

        print(f"opening {start_url}")
        await page.goto(start_url, wait_until="domcontentloaded", timeout=30_000)
        print("browse the portal by hand (calendar, Manage, appointments pages).")
        print("when done, CLOSE THE BROWSER WINDOW - the log is saved on exit.")
        await stop.wait()
        await recorder.drain()
        try:
            await browser.close()
        except Exception:
            pass  # already gone (user closed it)
    return recorder.entries


def summarize(entries: list[dict]) -> None:
    if not entries:
        print("no XHR/fetch traffic recorded - did the pages load?")
        return
    print(f"\n{len(entries)} XHR/fetch response(s) recorded.")
    print("Most likely slot-data endpoints (URL hints or JSON):\n")
    shown = 0
    for e in entries:
        path = urlparse(e["url"]).path.lower()
        if any(h in path for h in KEYWORD_HINTS) or "json" in e["content_type"]:
            print(f"  [{e['method']} {e['status']}] {e['url']}")
            if "json_preview" in e:
                print(f"      {e['json_preview'][:300]}")
            shown += 1
    if not shown:
        print("  (nothing matched the hints - inspect the saved log manually)")
    print("\nall endpoints, by frequency:")
    for url, n in Counter(e["url"].split("?")[0] for e in entries).most_common(15):
        print(f"  {n:4d}  {url}")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Record portal network traffic while you browse by hand (recon step 4)."
    )
    parser.add_argument("--config", default="config.yaml")
    parser.add_argument("--state-dir", default="state")
    args = parser.parse_args()

    try:
        cfg = load_config(args.config)
    except ConfigError as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return 2

    start_url = cfg.site.check_url
    if "TODO" in start_url:
        start_url = cfg.site.base_url
        print(f"check_url is still a TODO - starting from {start_url}; log in by hand in the window.")

    try:
        entries = asyncio.run(collect(cfg, start_url))
    except KeyboardInterrupt:
        print("\ninterrupted - nothing saved. Run again and close the browser window to finish.")
        return 1

    state_root = Path(args.state_dir)
    out = state_root / f"traffic-log-{datetime.now():%Y%m%d-%H%M%S}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(entries, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\nsaved {len(entries)} entries -> {out}")
    summarize(entries)
    return 0


if __name__ == "__main__":
    sys.exit(main())
