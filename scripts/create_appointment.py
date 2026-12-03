"""Fully automated appointment creation.

Opens a headed stealth browser, logs in, navigates to /book-appointment,
fills every step of the multi-step form with the applicant data from
config.yaml, and saves the session once the Slot Selection page appears.

The monitor (bls_bot run) will then poll for open slots and auto-book.

Usage:
    python scripts/create_appointment.py
    python scripts/create_appointment.py --account shalan --timeout 600
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import random
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bls_bot.browser import launch_browser, open_account_context
from bls_bot.config import Config, ConfigError, load_config
from bls_bot.session_store import storage_state_path
from playwright.async_api import Page, async_playwright

log = logging.getLogger("create_appointment")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")

# ── Slot-detection signals ───────────────────────────────────────────────────

SLOT_SIGNALS_URL = [
    "slot-selection", "slotselection", "slot_selection",
    "pick-slot", "pickslot", "choose-slot",
    "/booking/slot", "appointment-slot",
]
SLOT_SIGNALS_TEXT = [
    "No slots available right now",
    "Slot Selection</",
    "slotSelection",
    "Pick a slot",
    "Select a slot",
    "Available slots",
]

BOOKING_CONFIRMED_TEXT = [
    "booking confirmed", "appointment confirmed", "your appointment",
    "reference number", "thank you", "successfully booked",
]

FRAUD_SIGNALS = [
    "spainfraudcheck", "unusual activity detected", "requires verification", "BLS_Alert",
]

# ── Helpers ──────────────────────────────────────────────────────────────────

async def _type(el, text: str, delay_ms: float = 70) -> None:
    """Human-like keystroke typing."""
    await el.click()
    await asyncio.sleep(0.2 + random.random() * 0.2)
    await el.type(text, delay=delay_ms + random.random() * 30)
    await asyncio.sleep(0.1 + random.random() * 0.2)


async def _first_visible(page: Page, selector: str):
    loc = page.locator(selector)
    count = await loc.count()
    for i in range(count):
        el = loc.nth(i)
        try:
            if await el.is_visible():
                return el
        except Exception:
            pass
    return None


async def _click_next(page: Page) -> bool:
    """Click the Next/Continue/Submit button on the current step."""
    selectors = [
        'button:has-text("Continue")',
        'button:has-text("Next")',
        'button:has-text("Proceed")',
        'button:has-text("Submit")',
        'button[type="submit"]',
        'button:has-text("Book")',
    ]
    for sel in selectors:
        el = await _first_visible(page, sel)
        if el:
            await el.click()
            await page.wait_for_load_state("networkidle", timeout=15_000)
            await asyncio.sleep(1.5)
            return True
    return False


async def _select_option_by_text(page: Page, selector: str, text: str) -> bool:
    """Select a <select> option whose visible text contains `text`."""
    loc = page.locator(selector)
    if await loc.count() == 0:
        return False
    try:
        await loc.select_option(label=text)
        return True
    except Exception:
        pass
    # Fallback: iterate options
    opts = await loc.evaluate(
        "el => [...el.options].map(o => ({v: o.value, t: o.text}))"
    )
    for opt in opts:
        if text.lower() in opt["t"].lower():
            await loc.select_option(value=opt["v"])
            return True
    return False


async def _select_radio_or_button(page: Page, text: str) -> bool:
    """Click a radio button, pill button, or card whose label contains text."""
    for sel in [
        f'label:has-text("{text}")',
        f'button:has-text("{text}")',
        f'[role="radio"]:has-text("{text}")',
        f'[role="option"]:has-text("{text}")',
        f'div:has-text("{text}") input[type="radio"]',
    ]:
        el = await _first_visible(page, sel)
        if el:
            await el.click()
            await asyncio.sleep(0.5)
            return True
    return False


async def _check_fraud(page: Page) -> bool:
    url = page.url.lower()
    text = (await page.content()).lower()
    return any(sig.lower() in url or sig.lower() in text for sig in FRAUD_SIGNALS)


async def _is_at_slot_page(page: Page, slot_selector: str = "") -> bool:
    url = page.url.lower()
    for sig in SLOT_SIGNALS_URL:
        if sig.lower() in url:
            return True
    try:
        content = await page.content()
        for sig in SLOT_SIGNALS_TEXT:
            if sig.lower() in content.lower():
                return True
        if slot_selector:
            for sel in slot_selector.split(","):
                sel = sel.strip()
                if sel and await page.locator(sel).count() > 0:
                    return True
    except Exception:
        pass
    return False


# ── Login ────────────────────────────────────────────────────────────────────

async def _auto_login(page: Page, acc, base_url: str) -> bool:
    em = await _first_visible(page, 'input[type="email"], input[name="email"]')
    pw = await _first_visible(page, 'input[type="password"]')
    if not em or not pw:
        return False
    log.info("Filling login form for %s", acc.email)
    await _type(em, acc.email, delay_ms=65)
    await _type(pw, acc.password, delay_ms=75)
    await asyncio.sleep(1.2 + random.random() * 0.6)
    btn = await _first_visible(
        page, 'button[type="submit"], button:has-text("Login"), button:has-text("Sign in")'
    )
    if btn:
        await btn.click()
    else:
        await pw.press("Enter")
    try:
        await page.wait_for_url(
            lambda u: any(p in u for p in ("/my-account", "/manage", "/booking", "/book")),
            timeout=15_000,
        )
    except Exception:
        await page.wait_for_load_state("networkidle", timeout=12_000)
    logged = any(
        p in page.url for p in ("/my-account", "/manage", "/booking", "/book-appointment")
    )
    log.info("Login %s — URL: %s", "OK" if logged else "FAILED", page.url)
    return logged


# ── Form fill — Step by step ─────────────────────────────────────────────────

async def _fill_step_visa_category(page: Page, app: dict) -> bool:
    """Step: select visa category (Spain Schengen / National / etc.)."""
    visa = app.get("visa_category", "Schengen")
    # Try a visible <select>
    for sel in ['select[name*="visa"], select[name*="category"], select[id*="visa"]',
                'select']:
        if await _select_option_by_text(page, sel, visa):
            log.info("Selected visa category: %s", visa)
            await asyncio.sleep(0.5)
            return True
    # Try clickable cards / radio
    for label in [visa, "Schengen", "Tourist", "Short Stay"]:
        if await _select_radio_or_button(page, label):
            log.info("Clicked visa category card: %s", label)
            return True
    log.warning("Could not select visa category — continuing anyway")
    return True  # non-fatal; advance


async def _fill_step_applicant_count(page: Page, count: int = 1) -> bool:
    """Step: number of applicants."""
    for sel in [
        'input[type="number"]',
        'select[name*="count"], select[name*="applicant"], select[id*="count"]',
    ]:
        loc = page.locator(sel)
        if await loc.count() > 0 and await loc.first.is_visible():
            tag = await loc.first.evaluate("el => el.tagName")
            if tag == "SELECT":
                await loc.first.select_option(str(count))
            else:
                await loc.first.triple_click()
                await loc.first.type(str(count))
            log.info("Set applicant count: %s", count)
            return True
    # Card / button: "1 Applicant" etc.
    for label in [f"{count} Applicant", f"{count} Person", str(count)]:
        if await _select_radio_or_button(page, label):
            log.info("Selected applicant count card: %s", label)
            return True
    return True  # non-fatal


async def _fill_text_field(page: Page, selectors: list[str], value: str) -> bool:
    for sel in selectors:
        el = await _first_visible(page, sel)
        if el:
            await el.triple_click()
            await _type(el, value)
            log.info("Filled %s = %s", sel, value)
            return True
    return False


async def _fill_step_applicant_details(page: Page, app: dict) -> None:
    """Fill applicant personal info fields (name, passport, DOB, etc.)."""
    first = app.get("first_name", "")
    last = app.get("last_name", "")
    passport = app.get("passport_number", "")
    dob = app.get("date_of_birth", "")       # DD/MM/YYYY
    nationality = app.get("nationality", "")
    phone = app.get("phone", "")
    gender = app.get("gender", "Male")

    # First name
    await _fill_text_field(page, [
        'input[name*="first"], input[id*="first"], input[placeholder*="First"]',
        'input[name*="given"], input[id*="given"]',
        'input[autocomplete="given-name"]',
    ], first)

    # Last name
    await _fill_text_field(page, [
        'input[name*="last"], input[id*="last"], input[placeholder*="Last"]',
        'input[name*="surname"], input[id*="surname"]',
        'input[autocomplete="family-name"]',
    ], last)

    # Passport number
    if passport:
        await _fill_text_field(page, [
            'input[name*="passport"], input[id*="passport"]',
            'input[placeholder*="assport"], input[placeholder*="document"]',
        ], passport)

    # Date of birth
    if dob:
        # Try a date input first
        date_el = await _first_visible(page, 'input[type="date"]')
        if date_el:
            # Convert DD/MM/YYYY → YYYY-MM-DD for <input type="date">
            parts = dob.split("/")
            if len(parts) == 3:
                iso = f"{parts[2]}-{parts[1]}-{parts[0]}"
                await date_el.fill(iso)
                log.info("Filled DOB (date input): %s", iso)
        else:
            await _fill_text_field(page, [
                'input[name*="dob"], input[id*="dob"]',
                'input[name*="birth"], input[id*="birth"]',
                'input[placeholder*="birth"], input[placeholder*="Birth"]',
                'input[placeholder*="DD"], input[placeholder*="dd"]',
            ], dob)

    # Nationality (usually a select)
    if nationality:
        nat_selects = ['select[name*="nation"], select[id*="nation"]', 'select']
        found = False
        for sel in nat_selects:
            if await _select_option_by_text(page, sel, nationality):
                log.info("Selected nationality: %s", nationality)
                found = True
                break
        if not found:
            # Try text input (some portals use a searchable dropdown)
            await _fill_text_field(page, [
                'input[name*="nation"], input[id*="nation"]',
                'input[placeholder*="ation"]',
            ], nationality)

    # Gender
    await _select_radio_or_button(page, gender)

    # Phone
    if phone:
        await _fill_text_field(page, [
            'input[type="tel"]',
            'input[name*="phone"], input[id*="phone"]',
            'input[placeholder*="hone"]',
        ], phone)

    await asyncio.sleep(0.5)


async def _accept_terms(page: Page) -> None:
    """Check any terms & conditions / consent checkboxes."""
    checkboxes = page.locator('input[type="checkbox"]')
    count = await checkboxes.count()
    for i in range(count):
        cb = checkboxes.nth(i)
        try:
            if await cb.is_visible() and not await cb.is_checked():
                await cb.click()
                await asyncio.sleep(0.3)
                log.info("Checked checkbox %d", i)
        except Exception:
            pass


# ── Main per-account flow ────────────────────────────────────────────────────

async def _run_account(pw, name: str, cfg: Config, state_root: Path, timeout_s: int) -> bool:
    acc = next((a for a in cfg.accounts if a.name == name), cfg.accounts[0])
    # Read applicant data from config (stored under account.applicant)
    raw_acc = next(
        (r for r in (cfg.raw.get("accounts") or []) if r.get("name") == name),
        {}
    )
    app = raw_acc.get("applicant", {})
    app.setdefault("visa_category", "Schengen")

    base = cfg.site.base_url.rstrip("/")
    st_path = storage_state_path(state_root, name)

    log.info("[%s] Starting automated appointment creation", name)
    browser = await launch_browser(pw, headless=False, channel="")
    ctx = await open_account_context(
        browser, st_path if st_path.exists() else None, stealth=True
    )
    page = await ctx.new_page()

    try:
        # ── 1. Navigate to site root ──────────────────────────────────────
        log.info("[%s] Loading %s ...", name, base)
        await page.goto(base, wait_until="networkidle", timeout=30_000)
        await asyncio.sleep(3)

        if await _check_fraud(page):
            log.error("[%s] FRAUD CHECK PAGE — account is blocked. Unblock it manually at %s", name, page.url)
            print(f"\n[{name}] ⛔  Account flagged as suspicious!")
            print(f"[{name}]    URL: {page.url}")
            print(f"[{name}]    Action needed:")
            print(f"[{name}]    1. Open a NORMAL browser (Chrome/Edge, not this bot)")
            print(f"[{name}]    2. Go to spain-mauritania.blsinternational.com")
            print(f"[{name}]    3. Log in normally — check for a verification email")
            print(f"[{name}]    4. Complete any verification step BLS asks for")
            print(f"[{name}]    5. Once the account works normally, re-run this script")
            await browser.close()
            return False

        # ── 2. Auto-login if needed ───────────────────────────────────────
        em_loc = page.locator('input[type="email"]')
        if await em_loc.count() > 0 and await em_loc.first.is_visible():
            ok = await _auto_login(page, acc, base)
            if not ok:
                log.error("[%s] Login failed", name)
                await browser.close()
                return False
            st_path.parent.mkdir(parents=True, exist_ok=True)
            await ctx.storage_state(path=str(st_path))
        else:
            log.info("[%s] Already logged in", name)

        # ── 3. Navigate to /book-appointment via SPA link ─────────────────
        log.info("[%s] Navigating to /book-appointment ...", name)
        link = page.locator('a[href="/book-appointment"]').first
        if await link.count() > 0 and await link.is_visible():
            await link.click()
            await page.wait_for_load_state("networkidle", timeout=20_000)
        else:
            await page.goto(base + "/book-appointment", wait_until="networkidle", timeout=30_000)
        await asyncio.sleep(3)
        log.info("[%s] URL: %s", name, page.url)

        if await _check_fraud(page):
            log.error("[%s] Fraud check page after navigation", name)
            await browser.close()
            return False

        # ── 4. Multi-step form fill loop ──────────────────────────────────
        deadline = time.monotonic() + timeout_s
        step = 0
        last_url = ""

        while time.monotonic() < deadline:
            # Success condition: landed on slot selection
            if await _is_at_slot_page(page, cfg.site.slot_selector):
                log.info("[%s] ✓ Slot Selection page reached! URL: %s", name, page.url)
                st_path.parent.mkdir(parents=True, exist_ok=True)
                await ctx.storage_state(path=str(st_path))
                log.info("[%s] ✓ Session saved → %s", name, st_path)
                print(f"\n[{name}] ✓ DONE — slot selection reached. Bot is now monitoring for open slots.")
                print(f"       Run: python -m bls_bot run --config config.yaml --state-dir state")
                await browser.close()
                return True

            current_url = page.url
            if current_url != last_url:
                log.info("[%s] Step %d — URL: %s", name, step, current_url)
                last_url = current_url
                step += 1

            # Try to fill whatever is visible on the current step
            await _fill_step_visa_category(page, app)
            await asyncio.sleep(0.3)
            await _fill_step_applicant_count(page, count=1)
            await asyncio.sleep(0.3)
            await _fill_step_applicant_details(page, app)
            await asyncio.sleep(0.5)
            await _accept_terms(page)
            await asyncio.sleep(0.5)

            # Screenshot the step for debugging
            snap_dir = state_root / name / "form_steps"
            snap_dir.mkdir(parents=True, exist_ok=True)
            await page.screenshot(
                path=str(snap_dir / f"step{step:02d}.png"), full_page=True
            )

            # Advance to the next step
            advanced = await _click_next(page)
            if not advanced:
                log.warning("[%s] No Next button found on step %d — waiting 5s", name, step)
                await asyncio.sleep(5)
            else:
                await asyncio.sleep(2)

            if await _check_fraud(page):
                log.error("[%s] Fraud check page appeared mid-flow", name)
                await browser.close()
                return False

        log.error("[%s] Timed out after %ds", name, timeout_s)
        await browser.close()
        return False

    except Exception as exc:
        log.error("[%s] Exception: %s", name, exc, exc_info=True)
        try:
            await browser.close()
        except Exception:
            pass
        return False


# ── Entry point ───────────────────────────────────────────────────────────────

async def run_all(cfg: Config, accounts, state_root: Path, timeout_s: int) -> int:
    async with async_playwright() as pw:
        ok = 0
        for acc in accounts:
            if await _run_account(pw, acc.name, cfg, state_root, timeout_s):
                ok += 1
        return ok


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Fully-automated appointment creation — no human interaction needed."
    )
    parser.add_argument("--account", help="Account name (default: first in config)")
    parser.add_argument("--config", default="config.yaml")
    parser.add_argument("--state-dir", default="state")
    parser.add_argument("--timeout", type=int, default=300,
                        help="Seconds before giving up (default 300)")
    args = parser.parse_args()

    try:
        cfg = load_config(args.config)
    except ConfigError as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return 2

    accounts = cfg.accounts
    if args.account:
        accounts = [a for a in cfg.accounts if a.name == args.account]
        if not accounts:
            print(f"no account named {args.account!r}", file=sys.stderr)
            return 2
    else:
        accounts = accounts[:1]

    state_root = Path(args.state_dir)
    try:
        ok = asyncio.run(run_all(cfg, accounts, state_root, args.timeout))
    except KeyboardInterrupt:
        print("\nInterrupted.")
        return 1
    return 0 if ok == len(accounts) else 1


if __name__ == "__main__":
    sys.exit(main())
