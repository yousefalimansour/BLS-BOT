"""Shared fixtures: a local fake portal + a Chromium runner for the browser tests.

The fake portal mimics the *shape* of the real flow (form login that
redirects, cookie session, appointments page that bounces logged-out users
to the login page). It never touches the live site. Its markup is generic
placeholder HTML, not the real BLS DOM - replace/extend the fixtures in
tests/fixtures/ with saved real pages once recon is done.
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

FIXTURES = Path(__file__).parent / "fixtures"

LOGIN_FORM = """<!doctype html><html><body>
<!-- hidden decoy copy, like the real BLS "Global" login pages carry several
     (see docs/REPOS.md) - a naive .first must NOT fill/trust this one -->
<form style="display:none" method="post" action="/decoy">
  <input type="email" name="DecoyEmail">
  <input type="password" name="DecoyPassword">
</form>
<form method="post" action="/login">
  <input type="email" name="Email">
  <input type="password" name="Password">
  <button type="submit">Login</button>
</form>
{extra}
</body></html>"""

HOME = '<!doctype html><html><body><h1>Welcome back</h1><a id="logout">Logout</a></body></html>'


class FakePortal:
    """Mutable server-side state the tests poke at."""

    def __init__(self) -> None:
        self.appointments_html = (FIXTURES / "appointments_with_slots.html").read_text("utf-8")
        self.login_extra_html = ""      # e.g. a challenge marker
        self.login_post_delay = 0.4     # seconds; makes the post-submit navigation race visible
        self.accept_password = "pw"
        self.slots_json = {"available": [{"date": "2026-12-05", "time": "08:50 AM"}]}
        self.login_posts = 0
        self.appointments_status = 200  # override to test 403/429/5xx classification
        self.base_url = ""


def _make_handler(portal: FakePortal):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):  # keep pytest output clean
            pass

        def _logged_in(self) -> bool:
            return "sid=ok" in (self.headers.get("Cookie") or "")

        def _send(
            self, code: int, body: str = "", headers: dict | None = None,
            ctype: str = "text/html; charset=utf-8",
        ) -> None:
            data = body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            path = self.path.split("?")[0]
            if path == "/login":
                if self._logged_in():
                    return self._send(302, headers={"Location": "/home"})
                return self._send(200, LOGIN_FORM.format(extra=portal.login_extra_html))
            if path == "/home":
                return self._send(200, HOME)
            if path == "/appointments":
                if not self._logged_in():
                    return self._send(302, headers={"Location": "/login?ReturnUrl=/appointments"})
                return self._send(portal.appointments_status, portal.appointments_html)
            if path == "/api/slots":  # JSON slot endpoint shape, for capture/JSON-path tests
                if not self._logged_in():
                    return self._send(401, json.dumps({"error": "unauthorized"}), ctype="application/json")
                return self._send(200, json.dumps(portal.slots_json), ctype="application/json")
            return self._send(404, "not found")

        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length).decode("utf-8")
            portal.login_posts += 1
            time.sleep(portal.login_post_delay)
            if f"Password={portal.accept_password}" in body:
                return self._send(302, headers={"Location": "/home", "Set-Cookie": "sid=ok; Path=/"})
            return self._send(200, LOGIN_FORM.format(extra="<p>Invalid credentials</p>"))

    return Handler


@pytest.fixture
def fake_portal():
    portal = FakePortal()
    server = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(portal))
    portal.base_url = f"http://127.0.0.1:{server.server_address[1]}"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield portal
    finally:
        server.shutdown()
        server.server_close()


def site_cfg_for(portal: FakePortal, **overrides) -> SimpleNamespace:
    cfg = dict(
        base_url=portal.base_url,
        login_path="/login",
        check_url=portal.base_url + "/appointments",
        slot_selector=".slot.available",
        date_attribute="data-date",
        logged_in_selector="",
    )
    cfg.update(overrides)
    return SimpleNamespace(**cfg)


@pytest.fixture
def run_in_browser():
    """Run `async fn(browser)` in a fresh headless Chromium; skip if not installed."""
    pytest.importorskip("playwright")
    from playwright.async_api import Error as PlaywrightError
    from playwright.async_api import async_playwright

    def runner(fn):
        async def main():
            async with async_playwright() as pw:
                try:
                    browser = await pw.chromium.launch(headless=True)
                except PlaywrightError as exc:
                    pytest.skip(f"chromium not installed (playwright install chromium): {exc}")
                try:
                    return await fn(browser)
                finally:
                    await browser.close()

        return asyncio.run(main())

    return runner
