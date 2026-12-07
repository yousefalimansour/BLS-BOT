"""Per-account polling task: fetch -> diff -> alert -> humanized sleep.

One task per account, fully isolated: own browser context, own storage
state, own seen-slot memory. Each poll ends in slot data or a typed
PollProblem (bls_site.py), which already carries how to react - alert or
not, which chat, whether to force a fresh login, whether to back off hard
or just retry shortly. One account failing never affects the others.
"""

from __future__ import annotations

import asyncio
import logging
import random
from pathlib import Path

from .bls_site import PollProblem, RateLimited, SiteBlocked, SiteSession
from .booker import book_slot
from .browser import open_account_context
from .config import AccountCfg, Config
from .humanize import brief_pause, human_sleep
from .netlog import NetLogger
from .notifier import TelegramNotifier, format_alert
from .session_store import SeenSlots, SlotHistory, storage_state_path

log = logging.getLogger(__name__)


async def _sleep_or_stop(stop: asyncio.Event, seconds: float) -> None:
    """Sleep, but return immediately if a shutdown is requested."""
    try:
        await asyncio.wait_for(stop.wait(), timeout=seconds)
    except asyncio.TimeoutError:
        pass


async def poll_account(
    cfg: Config,
    account: AccountCfg,
    browser,
    notifier: TelegramNotifier,
    stop: asyncio.Event,
    state_root: Path,
    is_cdp: bool = False,
) -> None:
    s = cfg.settings
    acc_dir = state_root / account.name
    seen = SeenSlots(acc_dir / "seen_slots.json")
    history = SlotHistory(acc_dir / "slot_history.jsonl")
    st_path = storage_state_path(state_root, account.name)
    backoff = s.backoff_initial_seconds
    problems = 0  # consecutive non-quiet PollProblems since the last success
    healthy = False
    session: SiteSession | None = None
    netlog: NetLogger | None = None

    log.info("[%s] task started", account.name)
    try:
        while not stop.is_set():
            try:
                # Proactive session rotation: close + re-login before the
                # 15-min server-side session kill (we rotate at 12 min).
                if healthy and session is not None and session.needs_rotation():
                    age = int(session.session_age())
                    log.info(
                        "[%s] session age %ds >= limit, rotating proactively",
                        account.name, age,
                    )
                    healthy = False  # triggers rebuild below

                if not healthy:
                    if session is not None:
                        if netlog is not None:
                            await netlog.close()
                            netlog = None
                        await session.close()
                    # Brief pause between close and re-login to look natural
                    await _sleep_or_stop(stop, 3 + random.random() * 5)
                    if stop.is_set():
                        break
                    netlog = NetLogger(acc_dir / "netlogs", account.name)
                    context = await open_account_context(
                        browser, st_path, stealth=cfg.settings.stealth, is_cdp=is_cdp
                    )
                    session = SiteSession(
                        context, cfg.site, account.email, account.password, st_path,
                        signatures=cfg.signatures, netlog=netlog, is_cdp=is_cdp,
                        session_max_age=s.session_max_age_seconds,
                    )
                    await session.ensure_logged_in()
                    healthy = True
                    problems = 0
                    backoff = s.backoff_initial_seconds
                    await notifier.send(
                        f"[{account.name}] session (re)started - monitoring.", urgent=False
                    )

                slots = await session.fetch_availability()
            except PollProblem as exc:
                if exc.quiet:
                    # Transient hiccup (e.g. site overloaded at drop time): a
                    # short fixed retry, no alert, no streak, no backoff growth.
                    log.info("[%s] %s: %s", account.name, exc.label, exc)
                    await _sleep_or_stop(stop, s.overloaded_retry_seconds)
                    continue

                problems += 1
                log.warning("[%s] %s (#%d): %s", account.name, exc.label, problems, exc)

                # Rate-limited or blocked while not yet logged in: jumping
                # straight back to ensure_logged_in() would burn another
                # login attempt against the limit.  Use a much longer floor.
                if isinstance(exc, (RateLimited, SiteBlocked)) and not healthy:
                    wait = max(backoff, 600)  # at least 10 min
                    log.warning(
                        "[%s] rate-limited during login — waiting %ds before retrying",
                        account.name, int(wait),
                    )
                    await notifier.send(
                        f"[{account.name}] {exc.label} during LOGIN — "
                        f"cooling off {int(wait)}s before next attempt.",
                        urgent=True,
                    )
                    await _sleep_or_stop(stop, wait)
                    backoff = min(wait * 2, s.backoff_max_seconds)
                    continue

                if exc.alert:
                    await notifier.send(
                        f"[{account.name}] {exc.label} (#{problems}) - backing off "
                        f"{int(backoff)}s. {exc}",
                        urgent=exc.urgent,
                    )
                if exc.rebuild or (healthy and exc.escalate and problems >= s.max_consecutive_challenges):
                    healthy = False  # force a fresh login + context on the next loop
                    problems = 0
                await _sleep_or_stop(stop, backoff)
                backoff = min(backoff * 2, s.backoff_max_seconds)
                continue
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                healthy = False  # rebuild context + session from scratch
                log.error("[%s] poll failed, will rebuild and retry: %s", account.name, exc)
                await notifier.send(
                    f"[{account.name}] poll failed ({exc}) - retrying with backoff.",
                    urgent=False,
                )
                await _sleep_or_stop(stop, backoff)
                backoff = min(backoff * 2, s.backoff_max_seconds)
                continue

            problems = 0
            backoff = s.backoff_initial_seconds
            history.update(slots)  # only on a genuine read, never on a failed poll
            new = seen.diff(slots)
            if new:
                lines = [f"{d}: {', '.join(ls)}" for d, ls in sorted(new.items())]
                await notifier.send(format_alert(account.name, lines, cfg.site.check_url), urgent=True)
                # --- AUTO-BOOKING ---
                if cfg.booking.enabled and session is not None:
                    await _attempt_booking(cfg, account, session, new, notifier, acc_dir)
                await brief_pause()  # act, then breathe - no machine-gun follow-ups
            await human_sleep(s.min_interval_seconds, s.max_interval_seconds)
    finally:
        if netlog is not None:
            await netlog.close()
        if session is not None:
            await session.close()
        log.info("[%s] task stopped", account.name)


async def _attempt_booking(
    cfg, account, session, new_slots: dict, notifier, acc_dir
) -> None:
    """Try to book the first available slot matching the preference."""
    pref = cfg.booking.slot_preference.lower()
    proof_dir = acc_dir / "booking_proofs"

    # Pick first slot: prefer the configured preference (Normal/Premium)
    target_date, target_label = None, None
    for date, labels in sorted(new_slots.items()):
        for label in labels:
            if not pref or pref in label.lower():
                target_date, target_label = date, label
                break
        if target_date:
            break
    if not target_date:
        # No preference match - take absolutely first slot
        target_date, target_label = next(
            ((d, ls[0]) for d, ls in sorted(new_slots.items()) if ls), (None, None)
        )
    if not target_date:
        return

    log.info("[%s] auto-booking: %s / %s", account.name, target_date, target_label)
    await notifier.send(
        f"[{account.name}] AUTO-BOOKING slot: {target_date} - {target_label}",
        urgent=True,
    )
    try:
        result = await book_slot(
            session, target_date, target_label, proof_dir,
            confirm_selector=cfg.booking.confirm_selector,
        )
        if result["success"]:
            msg = (
                f"[{account.name}] BOOKING CONFIRMED: {target_date} - {target_label}\n"
                f"Proof: {result.get('screenshot', 'see booking_proofs/')}"
            )
            log.info(msg)
            await notifier.send(msg, urgent=True)
        else:
            reason = result.get("reason", "unknown")
            log.warning("[%s] booking FAILED: %s", account.name, reason)
            await notifier.send(
                f"[{account.name}] BOOKING FAILED: {reason}\nManual booking needed: {cfg.site.check_url}",
                urgent=True,
            )
    except Exception as exc:
        log.error("[%s] booking exception: %s", account.name, exc)
        await notifier.send(
            f"[{account.name}] BOOKING ERROR: {exc}\nManual booking needed: {cfg.site.check_url}",
            urgent=True,
        )
