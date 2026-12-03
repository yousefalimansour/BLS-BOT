"""One-time interactive login per account - run this on YOUR machine, headed.

You log in by hand in the opened browser window (no passwords typed in the
terminal); the script waits, then saves the session to
state/<account>/storage_state.json. The 24/7 monitor then reuses that
session and only re-logs-in automatically when it dies - which keeps
automated login attempts (the most rate-limited, most monitored step) to a
minimum.

Usage (from the repo root):
    python scripts/bootstrap_session.py                # all accounts, one by one
    python scripts/bootstrap_session.py --account admin1
"""

from __future__ import annotations

import argparse
import asyncio
import random
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bls_bot.bls_site import LOGIN_FIELD_SELECTOR, PASSWORD_FIELD_SELECTOR  # noqa: E402
from bls_bot.config import Config, ConfigError, load_config  # noqa: E402
from bls_bot.session_store import storage_state_path  # noqa: E402


async def _first_visible(page, selector: str):
    """First genuinely visible match, scanning past hidden decoy copies.

    Some BLS login pages carry several hidden duplicate field sets; `.first`
    can silently land on one of those (see docs/REPOS.md), so every visible
    check in this script scans instead of trusting the first match.
    """
    loc = page.locator(selector)
    try:
        count = await loc.count()
    except Exception:
        return None
    for i in range(count):
        item = loc.nth(i)
        try:
            if await item.is_visible():
                return item
        except Exception:
            continue
    return None


FRAUD_SIGNALS = [
    "spainfraudcheck", "unusual activity detected", "BLS_Alert", "requires verification"
]


async def _is_fraud_page(page) -> bool:
    url = page.url.lower()
    try:
        content = (await page.content()).lower()
    except Exception:
        content = ""
    return any(s.lower() in url or s.lower() in content for s in FRAUD_SIGNALS)


async def _is_logged_in(page, logged_in_selector: str) -> bool:
    if await _is_fraud_page(page):
        return False  # fraud check page ≠ logged in
    if logged_in_selector:
        return await _first_visible(page, logged_in_selector) is not None
    return await _first_visible(page, LOGIN_FIELD_SELECTOR) is None


async def bootstrap_account(pw, name: str, login_url: str, state_root: Path, cfg: Config) -> bool:
    from bls_bot.browser import launch_browser, open_account_context

    st_path = storage_state_path(state_root, name)
    browser = await launch_browser(
        pw, headless=False, channel=cfg.settings.browser_channel
    )
    context = await open_account_context(
        browser, st_path if st_path.exists() else None, stealth=cfg.settings.stealth
    )
    page = await context.new_page()
    await page.goto(login_url, wait_until="networkidle", timeout=30_000)

    if await _is_fraud_page(page):
        print(f"[{name}] ⛔  FRAUD CHECK PAGE — account blocked by BLS (URL: {page.url})")
        print(f"[{name}]    Check legendary.shalan@gmail.com for a BLS verification email.")
        print(f"[{name}]    Or use: python scripts/bootstrap_with_profile.py")
        await browser.close()
        return False

    if await _is_logged_in(page, cfg.site.logged_in_selector):
        print(f"[{name}] saved session looks valid on the login page - nothing to do.")
        st_path.parent.mkdir(parents=True, exist_ok=True)
        await context.storage_state(path=str(st_path))
        await browser.close()
        return True

    # --- Attempt auto-login first --------------------------------------------
    acc = next((a for a in cfg.accounts if a.name == name), None)
    if acc:
        print(f"[{name}] Attempting auto-login as {acc.email}...")
        email_field = await _first_visible(page, LOGIN_FIELD_SELECTOR)
        pw_field = await _first_visible(page, PASSWORD_FIELD_SELECTOR)
        if email_field and pw_field:
            await email_field.click()
            await asyncio.sleep(0.3 + random.random() * 0.3)
            await email_field.type(acc.email, delay=60 + random.random() * 60)
            await asyncio.sleep(0.4 + random.random() * 0.4)
            await pw_field.click()
            await asyncio.sleep(0.2 + random.random() * 0.3)
            await pw_field.type(acc.password, delay=70 + random.random() * 50)
            await asyncio.sleep(1.2 + random.random() * 0.8)
            submit_loc = page.locator(
                'button[type="submit"], input[type="submit"], '
                'button:has-text("Login"), button:has-text("Sign in")'
            )
            if await submit_loc.count() > 0:
                await submit_loc.first.click()
            else:
                await pw_field.press("Enter")
            # Give reCAPTCHA time to verify
            try:
                await page.wait_for_url(
                    lambda url: any(
                        p in url for p in ("/my-account", "/manage", "/booking", "/appointments")
                    ),
                    timeout=15_000,
                )
                if await _is_logged_in(page, cfg.site.logged_in_selector):
                    print(f"[{name}] Auto-login succeeded!")
                    st_path.parent.mkdir(parents=True, exist_ok=True)
                    await context.storage_state(path=str(st_path))
                    print(f"[{name}] Session saved -> {st_path}")
                    await browser.close()
                    return True
            except Exception:
                pass
            print(f"[{name}] Auto-login did not complete (reCAPTCHA may require manual solve).")

    print(f"\n[{name}] ════════════════════════════════════════════════════")
    print(f"[{name}]  A browser window is open — log in there by hand.")
    print(f"[{name}]  Solve any CAPTCHA or 2FA in the browser itself.")
    print(f"[{name}]  This script saves automatically once it detects")
    print(f"[{name}]  that you are logged in (polls every 2 seconds).")
    print(f"[{name}] ════════════════════════════════════════════════════")

    # Poll until the session is valid (up to 10 minutes)
    deadline = time.monotonic() + 600
    last_status = time.monotonic()
    logged_in = False
    while time.monotonic() < deadline:
        await asyncio.sleep(2)
        try:
            if await _is_logged_in(page, cfg.site.logged_in_selector):
                logged_in = True
                break
        except Exception:
            pass
        if time.monotonic() - last_status >= 15:
            remaining = int(deadline - time.monotonic())
            print(f"[{name}] waiting for login… {remaining}s left  (URL: {page.url})")
            last_status = time.monotonic()

    if not logged_in:
        print(f"[{name}] timed out waiting for login — session NOT saved.")
        await browser.close()
        return False

    st_path.parent.mkdir(parents=True, exist_ok=True)
    await context.storage_state(path=str(st_path))
    print(f"[{name}] session saved -> {st_path}")
    await browser.close()
    return True


async def run_all(cfg: Config, accounts, state_root: Path) -> int:
    from playwright.async_api import async_playwright

    login_url = cfg.site.base_url.rstrip("/") + cfg.site.login_path
    ok = 0
    async with async_playwright() as pw:
        for acc in accounts:
            print()
            if await bootstrap_account(pw, acc.name, login_url, state_root, cfg):
                ok += 1
    return ok


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Interactive first login per account; saves the session the monitor reuses."
    )
    parser.add_argument("--account", help="bootstrap only this account name (default: all)")
    parser.add_argument("--config", default="config.yaml")
    parser.add_argument("--state-dir", default="state")
    args = parser.parse_args()

    try:
        cfg = load_config(args.config)
    except ConfigError as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return 2

    accounts = cfg.accounts
    if args.account:
        accounts = [a for a in accounts if a.name == args.account]
        if not accounts:
            print(f"no account named {args.account!r} in {args.config}", file=sys.stderr)
            return 2

    state_root = Path(args.state_dir)
    try:
        ok = asyncio.run(run_all(cfg, accounts, state_root))
    except KeyboardInterrupt:
        print("\ninterrupted - sessions already saved are kept.")
        return 1
    print(f"\ndone: {ok}/{len(accounts)} session(s) saved.")
    return 0 if ok == len(accounts) else 1


if __name__ == "__main__":
    sys.exit(main())
