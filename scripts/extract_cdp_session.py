"""Extract session from an already-running Chrome via CDP.

After logging into BLS in real Chrome (which passes the fraud check),
this script connects via CDP and saves the cookies + localStorage as
Playwright storage_state.json — the format the monitoring bot expects.

Usage:
    python scripts/extract_cdp_session.py
    python scripts/extract_cdp_session.py --account shalan
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bls_bot.config import ConfigError, load_config
from bls_bot.session_store import storage_state_path

log = logging.getLogger("extract_cdp")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")

CDP_URL = "http://localhost:9222"
BLS_DOMAIN = "spain-mauritania.blsinternational.com"


async def main(account_name: str, cfg_path: str, state_dir: str) -> int:
    cfg = load_config(cfg_path)
    acc = next((a for a in cfg.accounts if a.name == account_name), cfg.accounts[0])
    base = cfg.site.base_url.rstrip("/")
    st_path = storage_state_path(Path(state_dir), acc.name)

    from playwright.async_api import async_playwright

    async with async_playwright() as pw:
        log.info("Connecting to Chrome at %s ...", CDP_URL)
        try:
            browser = await pw.chromium.connect_over_cdp(CDP_URL)
        except Exception as e:
            log.error("Cannot connect to Chrome CDP at %s: %s", CDP_URL, e)
            log.error("Chrome must be started with: --remote-debugging-port=9222")
            return 1

        contexts = browser.contexts
        if not contexts:
            log.error("No browser contexts found")
            return 1

        ctx = contexts[0]
        pages = ctx.pages

        # Find the BLS page, or navigate to it
        bls_page = None
        for p in pages:
            if BLS_DOMAIN in p.url:
                bls_page = p
                log.info("Found BLS page: %s", p.url)
                break

        if bls_page is None:
            log.info("No BLS page open — navigating to %s", base)
            bls_page = pages[0] if pages else await ctx.new_page()
            await bls_page.goto(base, wait_until="networkidle", timeout=30_000)

        url = bls_page.url.lower()
        content = (await bls_page.content()).lower()
        fraud_signals = ["spainfraudcheck", "bls_alert", "unusual activity detected"]
        if any(s in url or s in content for s in fraud_signals):
            log.error("Account is still fraud-checked. Verify via email first.")
            return 1

        # Save storage state
        st_path.parent.mkdir(parents=True, exist_ok=True)
        await ctx.storage_state(path=str(st_path))
        log.info("Session saved → %s", st_path)
        print(f"\n✓ Session saved. Now run:\n"
              f"  python scripts/create_appointment.py")
        return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--account", default="shalan")
    parser.add_argument("--config", default="config.yaml")
    parser.add_argument("--state-dir", default="state")
    args = parser.parse_args()
    try:
        cfg = load_config(args.config)
    except ConfigError as exc:
        print(f"config error: {exc}", file=sys.stderr)
        sys.exit(2)
    sys.exit(asyncio.run(main(args.account, args.config, args.state_dir)))
