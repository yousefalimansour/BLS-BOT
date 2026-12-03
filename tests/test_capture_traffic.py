"""Recon recorder (scripts/capture_traffic.py) against the local fake portal."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from capture_traffic import TrafficRecorder  # noqa: E402


def test_recorder_keeps_json_bodies_and_sees_every_tab(fake_portal, run_in_browser):
    async def flow(browser):
        context = await browser.new_context()
        await context.add_cookies([{"name": "sid", "value": "ok", "url": fake_portal.base_url}])
        recorder = TrafficRecorder()
        recorder.attach(context)
        for _ in range(2):  # two tabs - the old version only listened to the first
            page = await context.new_page()
            await page.goto(fake_portal.base_url + "/home")
            await page.evaluate("fetch('/api/slots').then(r => r.json())")
        await recorder.drain()
        await context.close()  # bodies were read before closing - previews survive
        return recorder.entries

    entries = run_in_browser(flow)
    api = [e for e in entries if e["url"].endswith("/api/slots")]
    assert len(api) == 2
    assert all(e["method"] == "GET" and e["status"] == 200 for e in api)
    assert all('"2026-12-05"' in e["json_preview"] for e in api)
    assert not any(e["url"].endswith("/home") for e in entries)  # documents, not xhr/fetch
