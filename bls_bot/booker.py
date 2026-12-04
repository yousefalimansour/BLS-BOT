"""Auto-booking: click an available date in the slot selection modal, confirm.

Flow (inside the BLS slot selection modal dialog):
  1. The modal is already open (fetch_availability leaves it open when slots found)
  2. Click the target date button in the calendar
  3. Wait for time slots to appear
  4. Click the preferred time slot (Normal/Premium)
  5. Click "Confirm slot" button
  6. Screenshot the result as proof
"""

from __future__ import annotations

import asyncio
import logging
import time
from pathlib import Path

log = logging.getLogger(__name__)

DIALOG_SEL = '[role="dialog"][data-state="open"]'


async def book_slot(
    session,
    date: str,
    slot_label: str,
    proof_dir: Path,
    confirm_selector: str = "",
) -> dict:
    """Click a date in the slot modal calendar, pick a time, and confirm."""
    page = await session._get_page()
    result: dict = {"success": False, "url": "", "screenshot": None, "html": None}
    try:
        result["url"] = page.url

        # Ensure modal is open
        if await page.locator(DIALOG_SEL).count() == 0:
            log.info("[booker] modal not open, re-opening...")
            page = await session.open_slot_modal()

        # Step 1: Click the target date in the calendar
        day_num = slot_label.replace("Day ", "") if slot_label.startswith("Day ") else slot_label
        log.info("[booker] clicking date: %s (day %s)", date, day_num)

        day_clicked = False
        # Try clicking by data attributes first
        for attr in ("data-day", "data-date", "aria-label"):
            day_el = page.locator(f'{DIALOG_SEL} [{ attr }="{date}"]').first
            if await day_el.count() > 0 and await day_el.is_visible():
                await day_el.click()
                day_clicked = True
                break

        if not day_clicked:
            # Try clicking by visible text (day number)
            day_buttons = page.locator(
                f'{DIALOG_SEL} button[name="day"]:not([disabled]), '
                f'{DIALOG_SEL} td[role="gridcell"] button:not([disabled]):not([aria-disabled="true"]), '
                f'{DIALOG_SEL} [data-day]:not([aria-disabled="true"])'
            )
            for i in range(await day_buttons.count()):
                el = day_buttons.nth(i)
                text = (await el.inner_text()).strip()
                if text == day_num:
                    await el.click()
                    day_clicked = True
                    break

        if not day_clicked:
            log.warning("[booker] could not find day button for '%s'", date)
            result["reason"] = f"day '{date}' not clickable in calendar"
            await _save_proof(page, proof_dir, "booking-day-not-found", result)
            await session.close_slot_modal()
            return result

        await asyncio.sleep(2)
        log.info("[booker] date clicked, waiting for time slots...")

        # Step 2: Look for time slot buttons
        time_slot_sels = [
            f'{DIALOG_SEL} [class*="time-slot"]:not([disabled])',
            f'{DIALOG_SEL} [class*="slot"]:not([disabled])',
            f'{DIALOG_SEL} button:has-text("AM"), {DIALOG_SEL} button:has-text("PM")',
            f'{DIALOG_SEL} [role="option"]:not([aria-disabled="true"])',
        ]

        time_slot = None
        for sel in time_slot_sels:
            count = await page.locator(sel).count()
            if count > 0:
                log.info("[booker] found %d time slot(s) with selector: %s", count, sel)
                time_slot = page.locator(sel).first
                break

        if time_slot is None:
            # Maybe clicking the date auto-selects the slot — check if Confirm is enabled
            confirm_btn = page.locator(f'{DIALOG_SEL} button:has-text("Confirm slot")').first
            if await confirm_btn.count() > 0:
                is_disabled = await confirm_btn.is_disabled()
                if not is_disabled:
                    log.info("[booker] no time slots but Confirm is enabled — date may auto-select")
                    time_slot = None  # skip time slot click, go straight to confirm
                else:
                    log.warning("[booker] no time slots appeared and Confirm is disabled")
                    result["reason"] = "no time slots appeared after clicking date"
                    await _save_proof(page, proof_dir, "booking-no-time-slots", result)
                    await session.close_slot_modal()
                    return result

        if time_slot is not None:
            log.info("[booker] clicking first available time slot")
            await time_slot.click()
            await asyncio.sleep(1.5)

        # Step 3: Click Confirm
        confirm_btn = page.locator(f'{DIALOG_SEL} button:has-text("Confirm slot")').first
        if await confirm_btn.count() == 0:
            # Try broader selectors
            for sel in [
                f'{DIALOG_SEL} button:has-text("Confirm")',
                f'{DIALOG_SEL} button:has-text("Book")',
                f'{DIALOG_SEL} button[type="submit"]',
            ]:
                if await page.locator(sel).count() > 0:
                    confirm_btn = page.locator(sel).first
                    break

        if await confirm_btn.count() == 0 or await confirm_btn.is_disabled():
            log.warning("[booker] confirm button not found or disabled")
            result["reason"] = "confirm button not available"
            await _save_proof(page, proof_dir, "booking-no-confirm", result)
            await session.close_slot_modal()
            return result

        log.info("[booker] clicking Confirm slot")
        await confirm_btn.click()
        await asyncio.sleep(3)

        # Step 4: Check result
        await _save_proof(page, proof_dir, "booking-result", result)

        content = (await page.content()).lower()
        success_hints = [
            "confirmed", "booked", "appointment confirmed",
            "booking confirmed", "your appointment", "reference",
            "thank you", "success", "scheduled",
        ]
        failure_hints = ["error", "failed", "try again", "not available", "expired"]
        if any(h in content for h in success_hints):
            result["success"] = True
            log.info("[booker] BOOKING CONFIRMED: %s", page.url)
        elif any(h in content for h in failure_hints):
            result["success"] = False
            result["reason"] = "booking result page showed error/failure"
            log.warning("[booker] booking FAILED: %s", page.url)
        else:
            result["success"] = True
            result["reason"] = "result ambiguous — human verification needed"
            log.warning("[booker] booking result ambiguous - proof saved")

        await session.close_slot_modal()
        return result

    except Exception as exc:
        result["reason"] = str(exc)
        log.error("[booker] exception: %s", exc)
        try:
            await _save_proof(page, proof_dir, "booking-exception", result)
            await session.close_slot_modal()
        except Exception:
            pass
        raise


async def _save_proof(page, proof_dir: Path, tag: str, result: dict) -> None:
    """Save HTML + screenshot as booking proof."""
    try:
        Path(proof_dir).mkdir(parents=True, exist_ok=True)
        base = Path(proof_dir) / f"{tag}-{time.strftime('%Y%m%d-%H%M%S')}"
        try:
            html_path = base.with_suffix(".html")
            html_path.write_text(await page.content(), encoding="utf-8")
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
