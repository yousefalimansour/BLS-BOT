"""Automatic network traffic logger.

Attaches to a Playwright browser context and streams every request and
response to a JSONL file (state/<account>/netlogs/<timestamp>.jsonl) so
you can replay exactly what the site returned at every step — login page,
check_url, redirects, XHR data — without changing any bot behaviour.

Also snapshots page HTML + screenshots at named checkpoints (login,
after-login, check-page, booking-attempt, etc.) so a stale selector or a
new redirect is diagnosed in seconds instead of hours.

Usage: instantiate NetLogger, call attach(context), then call
capture() at key moments. The bot wires this up automatically via
SiteSession; you do not need to touch it manually.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from pathlib import Path

log = logging.getLogger(__name__)

# Resources to log body for (others: image/font/wasm — not useful, too large)
LOGGABLE_CONTENT_TYPES = ("json", "text/", "javascript", "html", "xml")
# Max bytes of response body to store (keeps logs manageable)
MAX_BODY_BYTES = 8_000


def _is_loggable(content_type: str) -> bool:
    ct = content_type.lower()
    return any(t in ct for t in LOGGABLE_CONTENT_TYPES)


class NetLogger:
    """Attaches to one browser context; writes streaming JSONL + snapshots."""

    def __init__(self, log_dir: Path, account: str):
        self._dir = Path(log_dir)
        self._dir.mkdir(parents=True, exist_ok=True)
        self._account = account
        ts = time.strftime("%Y%m%d-%H%M%S")
        self._jsonl_path = self._dir / f"netlog-{ts}.jsonl"
        self._snap_dir = self._dir / f"snaps-{ts}"
        self._snap_dir.mkdir(parents=True, exist_ok=True)
        self._pending: set[asyncio.Task] = set()
        self._fh = self._jsonl_path.open("a", encoding="utf-8")
        self._snap_n = 0
        log.debug("[netlog:%s] writing to %s", account, self._jsonl_path)

    # ------------------------------------------------------------------
    # Attach to context
    # ------------------------------------------------------------------

    def attach(self, context) -> None:
        """Call once after creating the browser context."""
        context.on("request", self._on_request)
        context.on("response", self._on_response_sync)

    # ------------------------------------------------------------------
    # Request hook (synchronous, just logs metadata)
    # ------------------------------------------------------------------

    def _on_request(self, req) -> None:
        entry = {
            "kind": "request",
            "t": time.time(),
            "method": req.method,
            "url": req.url,
            "resource_type": req.resource_type,
        }
        self._write(entry)

    # ------------------------------------------------------------------
    # Response hook (async body read, kicked off as a task)
    # ------------------------------------------------------------------

    def _on_response_sync(self, resp) -> None:
        task = asyncio.get_event_loop().create_task(self._on_response(resp))
        self._pending.add(task)
        task.add_done_callback(self._pending.discard)

    async def _on_response(self, resp) -> None:
        try:
            ct = (resp.headers or {}).get("content-type", "")
            entry: dict = {
                "kind": "response",
                "t": time.time(),
                "status": resp.status,
                "url": resp.url,
                "content_type": ct,
                "resource_type": resp.request.resource_type,
            }
            if _is_loggable(ct):
                try:
                    body = await resp.body()
                    text = body[:MAX_BODY_BYTES].decode("utf-8", errors="replace")
                    entry["body"] = text
                    if "json" in ct:
                        try:
                            entry["json"] = await resp.json()
                        except Exception:
                            pass
                except Exception:
                    pass
            self._write(entry)
        except Exception:
            pass  # page navigated away — keep going

    # ------------------------------------------------------------------
    # Named page snapshot (HTML + screenshot + summary line)
    # ------------------------------------------------------------------

    async def capture(self, page, tag: str) -> None:
        """Save page HTML, screenshot, and a summary log entry at a named step."""
        self._snap_n += 1
        base = self._snap_dir / f"{self._snap_n:03d}-{tag}"
        entry: dict = {
            "kind": "snapshot",
            "t": time.time(),
            "tag": tag,
            "url": page.url,
        }
        try:
            html = await page.content()
            html_path = base.with_suffix(".html")
            html_path.write_text(html, encoding="utf-8")
            entry["html_bytes"] = len(html)
            entry["html_file"] = html_path.name
        except Exception as exc:
            entry["html_error"] = str(exc)
        try:
            png_path = base.with_suffix(".png")
            await page.screenshot(path=str(png_path), full_page=True)
            entry["screenshot"] = png_path.name
        except Exception as exc:
            entry["screenshot_error"] = str(exc)
        self._write(entry)
        log.debug("[netlog:%s] snapshot %s -> %s", self._account, tag, base)

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------

    def _write(self, entry: dict) -> None:
        try:
            self._fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
            self._fh.flush()
        except Exception:
            pass

    async def close(self) -> None:
        """Drain pending body reads and close the log file."""
        if self._pending:
            await asyncio.wait(set(self._pending), timeout=5.0)
        try:
            self._fh.close()
        except Exception:
            pass
        self._print_summary()

    def _print_summary(self) -> None:
        """Print a human-readable summary of the most interesting entries."""
        try:
            lines = self._jsonl_path.read_text(encoding="utf-8").splitlines()
        except Exception:
            return
        entries = []
        for line in lines:
            try:
                entries.append(json.loads(line))
            except Exception:
                pass
        responses = [e for e in entries if e.get("kind") == "response"]
        snaps = [e for e in entries if e.get("kind") == "snapshot"]
        log.info(
            "[netlog:%s] session: %d requests, %d responses, %d snapshots -> %s",
            self._account,
            sum(1 for e in entries if e.get("kind") == "request"),
            len(responses),
            len(snaps),
            self._jsonl_path,
        )
        # Print JSON responses (most likely to contain slot data)
        json_responses = [r for r in responses if "json" in r.get("content_type", "")]
        if json_responses:
            log.info("[netlog:%s] JSON API calls found (%d):", self._account, len(json_responses))
            for r in json_responses[:20]:
                body_preview = str(r.get("json", r.get("body", "")))[:200]
                log.info("  [%s] %s  =>  %s", r["status"], r["url"], body_preview)
        # Print any blocked/error responses
        errors = [r for r in responses if r.get("status", 200) >= 400]
        if errors:
            log.warning("[netlog:%s] error responses (%d):", self._account, len(errors))
            for r in errors[:10]:
                log.warning("  [%s] %s", r["status"], r["url"])
