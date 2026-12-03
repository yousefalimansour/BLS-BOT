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
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bls_bot.bls_site import LOGIN_FIELD_SELECTOR  # noqa: E402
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


async def _is_logged_in(page, logged_in_selector: str) -> bool:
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

    if await _is_logged_in(page, cfg.site.logged_in_selector):
        print(f"[{name}] saved session looks valid on the login page - nothing to do.")
        await browser.close()
        return True

    print(f"[{name}] log in by hand in the opened browser window")
    print(f"[{name}] (solve any captcha / 2FA there - this script never touches them)")
    input(f"[{name}] press Enter here once you are logged in... ")

    # verify: reopen the login page in a fresh tab - a valid session should not show the form
    check = await context.new_page()
    await check.goto(login_url, wait_until="networkidle", timeout=30_000)
    logged_in = await _is_logged_in(check, cfg.site.logged_in_selector)
    await check.close()

    if not logged_in:
        print(f"[{name}] login page still shows the form - session did not stick; NOT saved.")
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
