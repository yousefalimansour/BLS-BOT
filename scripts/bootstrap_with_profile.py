"""Bootstrap a session using the real Chrome user profile.

Chrome must be CLOSED before running this. The script copies Chrome's Default
profile to a temporary directory (so the original is never touched), launches
Playwright with that copy, and uses the existing BLS cookies (if any).

If the saved session is still valid  → saves storage_state.json and exits.
If not logged in                     → auto-fills the login form and saves.
If fraud-check page appears          → prints instructions and exits with error.

Usage:
    Close Chrome first, then:
        python scripts/bootstrap_with_profile.py
        python scripts/bootstrap_with_profile.py --account shalan
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import random
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bls_bot.config import ConfigError, load_config
from bls_bot.session_store import storage_state_path
from playwright.async_api import async_playwright

log = logging.getLogger("bootstrap_profile")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")

CHROME_PROFILE_DIR = Path(r"C:\Users\morad\AppData\Local\Google\Chrome\User Data")
BRAVE_PROFILE_DIR = Path(r"C:\Users\morad\AppData\Local\BraveSoftware\Brave-Browser\User Data")

FRAUD_SIGNALS = [
    "spainfraudcheck", "unusual activity detected", "BLS_Alert", "requires verification"
]
LOGIN_TIMEOUT = 20


def _kill_chrome() -> None:
    """Kill all Chrome processes so the Cookies file is not locked."""
    result = subprocess.run(
        ["taskkill", "/F", "/IM", "chrome.exe"],
        capture_output=True, text=True
    )
    if "SUCCESS" in result.stdout or "chrome.exe" in result.stdout:
        log.info("Chrome processes terminated. Waiting for cleanup ...")
        time.sleep(3)
    else:
        log.info("No Chrome processes found (already closed)")


async def main(account_name: str, cfg_path: str, state_dir: str) -> int:
    cfg = load_config(cfg_path)
    acc = next((a for a in cfg.accounts if a.name == account_name), cfg.accounts[0])
    base = cfg.site.base_url.rstrip("/")
    st_path = storage_state_path(Path(state_dir), acc.name)

    # ── Kill Chrome so Cookies file is not locked ─────────────────────────────
    _kill_chrome()

    # ── Copy Chrome profile to a temp directory ──────────────────────────────
    src = CHROME_PROFILE_DIR
    if not src.exists():
        log.error("Chrome profile not found at %s", src)
        return 1

    tmp_dir = Path(tempfile.mkdtemp(prefix="bls_chrome_"))
    log.info("Copying Chrome profile %s → %s ...", src, tmp_dir)
    skipped, copied = [], 0

    def _copy_tree_tolerant(src_dir: Path, dst_dir: Path) -> None:
        nonlocal copied
        SKIP_DIRS = {"Cache", "Code Cache", "GPUCache", "Service Worker",
                     "CacheStorage", "File System", "blob_storage"}
        dst_dir.mkdir(parents=True, exist_ok=True)
        for item in src_dir.iterdir():
            if item.is_dir():
                if item.name in SKIP_DIRS:
                    continue
                _copy_tree_tolerant(item, dst_dir / item.name)
            else:
                dst = dst_dir / item.name
                try:
                    shutil.copy2(str(item), str(dst))
                    copied += 1
                except Exception:
                    skipped.append(item.name)

    _copy_tree_tolerant(src / "Default", tmp_dir / "Default")
    # Top-level Chrome files
    for f in src.glob("*"):
        if f.is_file():
            try:
                shutil.copy2(str(f), str(tmp_dir / f.name))
            except Exception:
                pass

    # The Cookies file is critical — if it was locked (Chrome still running),
    # warn the user but try to continue anyway.
    cookies_ok = (tmp_dir / "Default" / "Network" / "Cookies").exists()
    log.info("Profile copy: %d files copied, %d skipped. Cookies file: %s",
             copied, len(skipped), "OK" if cookies_ok else "MISSING (Chrome may still be open)")
    if not cookies_ok:
        print("\n⚠  WARNING: Chrome's Cookies file could not be copied (file locked).")
        print("   For best results, make sure Chrome is fully closed before running this.")
        print("   Continuing anyway with partial profile copy...\n")

    async with async_playwright() as pw:
        log.info("Launching Chrome with copied profile ...")
        ctx = await pw.chromium.launch_persistent_context(
            str(tmp_dir),
            channel="chrome",
            headless=False,
            args=["--disable-blink-features=AutomationControlled"],
            ignore_default_args=["--enable-automation"],
        )
        page = ctx.pages[0] if ctx.pages else await ctx.new_page()

        try:
            log.info("Navigating to %s ...", base)
            await page.goto(base, wait_until="networkidle", timeout=30_000)
            await asyncio.sleep(3)

            url = page.url.lower()
            content = (await page.content()).lower()

            # Fraud check?
            if any(s.lower() in url or s.lower() in content for s in FRAUD_SIGNALS):
                print("\n⛔  Fraud check page! Reference BLS-SEC-014.")
                print("   Check legendary.shalan@gmail.com for a verification email from BLS.")
                print("   Complete that verification, then run this script again.")
                await ctx.close()
                shutil.rmtree(tmp_dir, ignore_errors=True)
                return 1

            # Already logged in?
            em_count = await page.locator('input[type="email"]').count()
            if em_count == 0 and any(p in page.url for p in
                                     ("/my-account", "/manage", "/book")):
                log.info("Already logged in via Chrome profile! URL: %s", page.url)
            elif em_count > 0:
                # Login form visible — auto-fill
                log.info("Login form visible — auto-logging in as %s", acc.email)
                em = page.locator('input[type="email"]').first
                pw_field = page.locator('input[type="password"]').first
                await em.click()
                await asyncio.sleep(0.3 + random.random() * 0.3)
                await em.type(acc.email, delay=65 + random.random() * 30)
                await pw_field.click()
                await asyncio.sleep(0.3)
                await pw_field.type(acc.password, delay=75 + random.random() * 30)
                await asyncio.sleep(1.3 + random.random() * 0.5)
                btn = page.locator(
                    'button[type="submit"], button:has-text("Login")'
                ).first
                await btn.click()
                try:
                    await page.wait_for_url(
                        lambda u: any(p in u for p in
                                      ("/my-account", "/manage", "/book")),
                        timeout=15_000,
                    )
                except Exception:
                    await page.wait_for_load_state("networkidle", timeout=12_000)

                content2 = (await page.content()).lower()
                if any(s.lower() in content2 for s in
                       ["too many attempts", "please try again"]):
                    log.error("Still rate-limited — wait a few more minutes")
                    await ctx.close()
                    shutil.rmtree(tmp_dir, ignore_errors=True)
                    return 1

                if any(s.lower() in page.url.lower() or s.lower() in content2
                       for s in FRAUD_SIGNALS):
                    log.error("Fraud check appeared after login attempt")
                    await ctx.close()
                    shutil.rmtree(tmp_dir, ignore_errors=True)
                    return 1

                log.info("Login result URL: %s", page.url)
            else:
                log.info("Page at %s — checking ...", page.url)

            # Save storage state
            st_path.parent.mkdir(parents=True, exist_ok=True)
            await ctx.storage_state(path=str(st_path))
            log.info("✓ Session saved → %s", st_path)
            print(f"\n✓ Session saved. Now run:\n"
                  f"  python scripts/create_appointment.py")

        finally:
            await ctx.close()

    shutil.rmtree(tmp_dir, ignore_errors=True)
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
