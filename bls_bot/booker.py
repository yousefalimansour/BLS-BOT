"""Auto-booking step: click the slot, confirm, return proof.

This is gated behind `settings.auto_book: false` in config (default off).
When enabled and new slots appear, the bot navigates back to check_url,
finds the matching slot, clicks it, and screenshots the confirmation.

Booking flow (based on researched BLS portal patterns from docs/REPOS.md):
  1. Navigate to check_url (manage-appointments) - reuse logged-in session
  2. Wait for the calendar / slot grid to render
  3. If a preferred date is given, click that date on the Kendo calendar
  4. Find the target time-slot button and click it
  5. Click the confirm/continue button
  6. Screenshot the result and save as proof

The slot selector used here is the same as `site.slot_selector` in config.
The booking confirm button is guessed from common BLS patterns; override it
with `booking.confirm_selector` in config.yaml if the real one differs.

If the booking fails for any reason (selector mismatch, CAPTCHA appeared,
network error) the exception propagates to poller.py which alerts and backs
off — the same path as a poll failure. The session is NOT closed between
the slot-fetch and the booking attempt.
"""

from __future__ import annotations

import asyncio
import logging
import time
from pathlib import Path

log = logging.getLogger(__name__)

# Selectors for the confirm step, tried in order (first visible wins).
# "Confirm" and "Book" are common BLS portal button labels.
CONFIRM_SELECTORS = [
    'button:has-text("Confirm Appointment")',
    'button:has-text("Confirm")',
    'button:has-text("Book")',
    'button:has-text("Continue")',
    'button:has-text("Submit")',
    'button[type="submit"]',
    'input[type="submit"]',
]


async def _first_visible(page, selectors: list[str]):
    """Return the first visible element from a list of selectors."""
    for sel in selectors:
        loc = page.locator(sel)
        try:
            count = await loc.count()
        except Exception:
            continue
        for i in range(count):
            el = loc.nth(i)
            try:
                if await el.is_visible():
                    return el
            except Exception:
                continue
    return None


async def book_slot(
    session,
    date: str,
    slot_label: str,
    proof_dir: Path,
    confirm_selector: str = "",
) -> dict:
    """
    Navigate to the slot page and book the given slot.

    Parameters
    ----------
    session : SiteSession
        A warm, logged-in session.
    date : str
        The date string as returned by fetch_availability (used to match the slot).
    slot_label : str
        The slot label text (e.g. "8:50 AM") to click.
    proof_dir : Path
        Directory to save screenshot + HTML proof of the booking.
    confirm_selector : str
        CSS selector for the confirm button (overrides CONFIRM_SELECTORS).

    Returns
    -------
    dict with keys: success (bool), url (str), screenshot (str|None), html (str|None)
    """
    # Reuse the persistent page — it is already on the slot grid from
    # fetch_availability.  Opening a new page triggers "Session invalidated"
    # (React SPA re-runs auth/session on a fresh load).  Do NOT close this
    # page at the end; session.close() handles that.
    page = await session._get_page()
    result: dict = {"success": False, "url": "", "screenshot": None, "html": None}
    try:
        result["url"] = page.url

        # Slot grid should already be visible — the caller (poller) invokes us
        # immediately after fetch_availability(), which left the page on check_url
        # with the slot selector already matched.  Give it a short grace period
        # in case a React re-render is still in progress.
        try:
            await page.wait_for_selector(
                session._slot_selector, timeout=10_000
            )
        except Exception:
            # Grid gone — navigate back via SPA link (preserves auth context)
            log.info("[booker] slot grid not visible, re-navigating via SPA link")
            await session._spa_navigate(page, session._check_url)
            await session._raise_for_page(page, None, "booking: re-navigate")
            result["url"] = page.url
            try:
                await page.wait_for_selector(
                    session._slot_selector, timeout=15_000
                )
            except Exception:
                log.warning("[booker] slot selector timed out - slots may have disappeared")
                result["reason"] = "slots disappeared before booking"
                await _save_proof(page, proof_dir, "booking-no-slots", result)
                return result

        # Find and click the matching slot by label text
        target_slot = None
        all_slots = await page.locator(session._slot_selector).all()
        for slot_el in all_slots:
            try:
                text = (await slot_el.inner_text()).strip().replace("\n", " ")
                visible = await slot_el.is_visible()
                if visible and (slot_label in text or text in slot_label):
                    target_slot = slot_el
                    break
            except Exception:
                continue

        if target_slot is None:
            # Try a broader text search fallback
            try:
                target_slot = page.get_by_text(slot_label, exact=False)
                if not await target_slot.is_visible():
                    target_slot = None
            except Exception:
                target_slot = None

        if target_slot is None:
            log.warning("[booker] could not find slot '%s' on page", slot_label)
            result["reason"] = f"slot '{slot_label}' not found on page"
            await _save_proof(page, proof_dir, "booking-slot-not-found", result)
            return result

        log.info("[booker] clicking slot '%s'", slot_label)
        await target_slot.click()
        await asyncio.sleep(1.5)  # let any modal/confirmation render

        # Find and click confirm button
        confirm_sels = [confirm_selector] if confirm_selector else CONFIRM_SELECTORS
        confirm_btn = await _first_visible(page, confirm_sels)

        if confirm_btn is None:
            log.warning("[booker] no confirm button found after clicking slot")
            result["reason"] = "no confirm button appeared"
            await _save_proof(page, proof_dir, "booking-no-confirm", result)
            return result

        log.info("[booker] clicking confirm button")
        await confirm_btn.click()
        await page.wait_for_load_state("networkidle", timeout=20_000)
        await asyncio.sleep(1.0)

        # Save proof of whatever the page shows now
        await _save_proof(page, proof_dir, "booking-result", result)

        # Heuristic: success if the page does not show the slot form anymore
        content = (await page.content()).lower()
        success_hints = [
            "confirmed", "booked", "appointment confirmed",
            "booking confirmed", "your appointment", "reference",
            "thank you", "success",
        ]
        failure_hints = ["error", "failed", "try again", "not available"]
        if any(h in content for h in success_hints):
            result["success"] = True
            log.info("[booker] booking appears successful: %s", page.url)
        elif any(h in content for h in failure_hints):
            result["success"] = False
            result["reason"] = "booking result page showed error/failure text"
            log.warning("[booker] booking appears to have failed: %s", page.url)
        else:
            # Unknown result — treat as possibly successful, let human verify
            result["success"] = True
            result["reason"] = "result page did not match known patterns — human verification needed"
            log.warning("[booker] booking result ambiguous - saved proof for verification")

        return result

    except Exception as exc:
        result["reason"] = str(exc)
        log.error("[booker] exception during booking: %s", exc)
        try:
            await _save_proof(page, proof_dir, "booking-exception", result)
        except Exception:
            pass
        raise


async def _save_proof(page, proof_dir: Path, tag: str, result: dict) -> None:
    """Save HTML + screenshot as booking proof."""
    try:
        Path(proof_dir).mkdir(parents=True, exist_ok=True)
        base = Path(proof_dir) / f"{tag}-{time.strftime('%Y%m%d-%H%M%S')}"
        try:
            html = await page.content()
            html_path = base.with_suffix(".html")
            html_path.write_text(html, encoding="utf-8")
            result["html"] = str(html_path)
        except Exception:
            pass
        try:
            png_path = base.with_suffix(".png")
            await page.screenshot(path=str(png_path), full_page=True)
            result["screenshot"] = str(png_path)
            log.info("[booker] proof saved -> %s", png_path)
        except Exception:
            pass
    except Exception:
        pass
