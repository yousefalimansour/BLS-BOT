"""Login + availability fetch against the BLS portal for one account session.

Login is the hardest, most rate-limited step (meeting notes): sessions are
kept warm and reused via storage_state; re-login happens only when needed.

Every poll ends in exactly one outcome. Slot data is returned; anything else
is raised as a PollProblem subclass that carries its own handling policy
(alert? rebuild the session? short quiet retry?), so the poller can react
correctly without re-deciding. Nothing here tries to solve or bypass a
CAPTCHA, a block, or any other protection - those become a PollProblem and a
human is alerted.
"""

from __future__ import annotations

import asyncio
import logging
import random
import time
from pathlib import Path

from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from .config import DEFAULT_SIGNATURES
from .netlog import NetLogger

log = logging.getLogger(__name__)

DEFAULT_SESSION_MAX_AGE = 12 * 60  # fallback; config overrides this

# Generic guess at the login form's email field - replace with the real
# attributes from recon (RECON-CHECKLIST step 1). scripts/bootstrap_session.py
# imports this too, so there is one place to fix it.
LOGIN_FIELD_SELECTOR = 'input[type="email"], input[name*="mail" i], input[placeholder*="mail" i]'
PASSWORD_FIELD_SELECTOR = 'input[type="password"]'

# Re-save storage_state at most this often while polling, so a restart picks
# up refreshed cookies instead of stale ones (fewer forced re-logins).
STATE_REFRESH_SECONDS = 15 * 60


# --- Poll outcomes other than "here are the slots" -------------------------
#
# Each subclass sets its own policy so the poller does not have to branch on
# type for anything but the wording/urgency of the alert:
#   alert    - send a Telegram alert at all
#   urgent   - send it to the urgent chat (vs. the quieter status chat)
#   rebuild  - drop the context + re-login before the next attempt
#   escalate - after enough consecutive hits, force a rebuild anyway (a
#              session that keeps getting this outcome may itself be bad)
#   quiet    - this is a transient hiccup: short fixed retry, no exponential
#              backoff growth, and no streak counted against it
class PollProblem(Exception):
    """A poll that did not yield slot data. Base for all typed outcomes."""

    alert = True
    urgent = False
    rebuild = False
    escalate = True
    quiet = False
    label = "poll problem"


class SessionExpired(PollProblem, RuntimeError):
    """The check page bounced to the login form: the session is dead.

    Must never be mistaken for "no slots". Rebuilds + re-logs-in. Also a
    RuntimeError so code written against the earlier API still catches it.
    """

    rebuild = True
    label = "session expired"


class ChallengeDetected(PollProblem):
    """A CAPTCHA / number-grid / verification step: a human is needed.

    Not solved here by design. The name is kept for backwards compatibility.
    After enough consecutive occurrences (escalate=True, the default) a
    fresh login is attempted - mirroring the one-retry-then-relogin policy
    this class has always had.
    """

    label = "CAPTCHA / verification step (human needed)"


class SiteBlocked(PollProblem):
    """A hard bot block (e.g. Cloudflare "unusual activity" / 403).

    Backing off and alerting is the only correct response - there is no
    anti-detection layer to force past it (see README "Scope line"). Routed
    to the urgent chat. Does NOT force a fresh login while blocked: another
    login attempt against a block is unlikely to help and spends the
    scarcest resource (RECON-CHECKLIST: login is the most rate-limited step).
    """

    urgent = True
    escalate = False
    label = "blocked by the site"


class RateLimited(PollProblem):
    """The site asked us to slow down ("Too Many Requests" / 429).

    Same reasoning as SiteBlocked: urgent, but never forces a relogin.
    """

    urgent = True
    escalate = False
    label = "rate-limited by the site"


class SiteOverloaded(PollProblem):
    """Transient overload (5xx / "temporarily unavailable").

    Common exactly when slots drop, so it is NOT alerted and uses a short
    fixed retry instead of the long failure backoff - otherwise a drop is
    missed while the site is briefly struggling.
    """

    alert = False
    quiet = True
    escalate = False
    label = "site temporarily overloaded"


class SiteSession:
    """One account's browser session: warm login + availability fetch."""

    def __init__(
        self,
        context,
        site_cfg,
        email: str,
        password: str,
        storage_state_path: Path,
        signatures: dict[str, list[str]] | None = None,
        netlog: "NetLogger | None" = None,
        is_cdp: bool = False,
        session_max_age: float = DEFAULT_SESSION_MAX_AGE,
    ):
        self._context = context
        self._base = site_cfg.base_url.rstrip("/")
        self._login_url = self._base + site_cfg.login_path
        self._check_url = site_cfg.check_url
        self._slot_selector = site_cfg.slot_selector
        self._date_attribute = site_cfg.date_attribute
        self._logged_in_selector = getattr(site_cfg, "logged_in_selector", "") or ""
        self._email = email
        self._password = password
        self._storage_state_path = Path(storage_state_path)
        self._sig = signatures or {k: list(v) for k, v in DEFAULT_SIGNATURES.items()}
        self._last_state_save = 0.0
        self._netlog = netlog
        self._is_cdp = is_cdp
        self._page = None
        self._reused_existing_tab = False
        self._session_started = time.monotonic()
        self._session_max_age = session_max_age
        self._poll_count = 0
        if netlog:
            netlog.attach(context)

    async def _get_page(self):
        """Return the persistent page.

        In CDP mode, finds an existing BLS tab to avoid opening a new one
        (which would trigger session invalidation). Falls back to creating
        a new page if no BLS tab exists.
        """
        if self._page is not None and not self._page.is_closed():
            return self._page
        if self._is_cdp:
            for p in self._context.pages:
                if "blsinternational" in p.url and not p.url.startswith("blob:"):
                    self._page = p
                    self._reused_existing_tab = True
                    log.info("CDP: reusing existing BLS tab (%s)", p.url)
                    return self._page
            log.info("CDP: no existing BLS tab found, creating one")
            self._reused_existing_tab = False
        self._page = await self._context.new_page()
        return self._page

    async def close(self) -> None:
        try:
            if self._page and not self._page.is_closed():
                await self._page.close()
        except Exception:
            pass
        self._page = None
        try:
            await self._context.close()
        except Exception:
            pass

    def session_age(self) -> float:
        return time.monotonic() - self._session_started

    def needs_rotation(self) -> bool:
        return self.session_age() >= self._session_max_age

    def reset_session_timer(self) -> None:
        self._session_started = time.monotonic()
        self._poll_count = 0

    async def _human_mouse_scroll(self, page) -> None:
        """Simulate human-like mouse movement and scroll to look organic."""
        try:
            vw = page.viewport_size or {"width": 1280, "height": 720}
            w, h = vw["width"], vw["height"]
            x = random.randint(int(w * 0.2), int(w * 0.8))
            y = random.randint(int(h * 0.2), int(h * 0.6))
            await page.mouse.move(x, y, steps=random.randint(5, 15))
            await asyncio.sleep(random.uniform(0.3, 0.8))
            scroll_y = random.randint(50, 300) * random.choice([1, -1])
            await page.mouse.wheel(0, scroll_y)
            await asyncio.sleep(random.uniform(0.2, 0.5))
        except Exception:
            pass

    # --- page inspection ---------------------------------------------------

    @staticmethod
    async def _content(page) -> str:
        try:
            return (await page.content()).lower()
        except Exception:
            return ""

    def _match(self, text: str, category: str) -> bool:
        return any(sig.lower() in text for sig in self._sig.get(category, ()))

    async def _raise_for_page(self, page, response, where: str) -> None:
        """Classify a freshly loaded page; raise the matching PollProblem.

        Order matters: rate-limit and hard block take priority over a generic
        5xx, and a verification step is only considered once none of those hit.
        """
        status = response.status if response is not None else None
        text = await self._content(page)

        if status == 429 or self._match(text, "rate_limited"):
            raise RateLimited(f"{where} (HTTP {status})")
        if status == 403 or self._match(text, "blocked"):
            raise SiteBlocked(f"{where} (HTTP {status})")
        if (status is not None and status >= 500) or self._match(text, "overloaded"):
            raise SiteOverloaded(f"{where} (HTTP {status})")
        if self._match(text, "needs_human"):
            raise ChallengeDetected(f"{where}: verification step served")

    async def _first_visible(self, page, selector: str):
        """First genuinely visible match, scanning past decoy/hidden copies.

        BLS login forms carry up to ten hidden duplicate field sets; `.first`
        can land on a hidden one, so never trust it (see docs/REPOS.md).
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

    async def _login_form_visible(self, page) -> bool:
        for selector in (LOGIN_FIELD_SELECTOR, PASSWORD_FIELD_SELECTOR):
            if await self._first_visible(page, selector) is not None:
                return True
        return False

    async def _is_logged_in(self, page) -> bool:
        """True when the session is valid.

        Prefers a positive marker (logged_in_selector, e.g. a Logout link);
        falls back to "no login form is visible" when none is configured.
        """
        if self._logged_in_selector:
            return await self._first_visible(page, self._logged_in_selector) is not None
        return not await self._login_form_visible(page)

    # --- state + snapshots -------------------------------------------------

    async def _save_state(self) -> None:
        self._storage_state_path.parent.mkdir(parents=True, exist_ok=True)
        await self._context.storage_state(path=str(self._storage_state_path))
        self._last_state_save = time.monotonic()

    async def _refresh_state(self) -> None:
        """Best-effort periodic re-save; a failure here is not a poll failure."""
        if time.monotonic() - self._last_state_save < STATE_REFRESH_SECONDS:
            return
        try:
            await self._save_state()
        except Exception as exc:
            log.warning("could not refresh storage state: %s", exc)

    async def _snapshot(self, page, tag: str) -> None:
        """Save HTML + screenshot of an unrecognised page for later diagnosis.

        A silent selector break is the classic way a monitor "works" while
        seeing nothing; a snapshot turns the fix into a quick DOM diff.
        """
        try:
            d = self._storage_state_path.parent / "snapshots"
            d.mkdir(parents=True, exist_ok=True)
            base = d / f"{tag}-{time.strftime('%Y%m%d-%H%M%S')}"
            try:
                base.with_suffix(".html").write_text(await page.content(), encoding="utf-8")
            except Exception:
                pass
            try:
                await page.screenshot(path=str(base.with_suffix(".png")), full_page=True)
            except Exception:
                pass
            log.info("saved diagnostic snapshot %s.*", base)
        except Exception as exc:
            log.warning("could not save snapshot: %s", exc)

    # --- login -------------------------------------------------------------

    async def ensure_logged_in(self) -> None:
        """Ensure the session is authenticated.

        In CDP mode, checks the existing BLS tab's state without navigating
        away (which would break the React session). Only falls back to a
        full login if the existing tab shows the login form.
        """
        page = await self._get_page()

        if self._is_cdp and self._reused_existing_tab and "blsinternational" in page.url:
            if self._netlog:
                await self._netlog.capture(page, "login-page")
            if await self._is_logged_in(page):
                log.info("CDP: existing tab is authenticated, skipping login")
                await self._refresh_state()
                return
            log.info("CDP: existing tab shows login form, will log in")

        response = await page.goto(
            self._login_url, wait_until="networkidle", timeout=30_000
        )
        if self._netlog:
            await self._netlog.capture(page, "login-page")
        await self._raise_for_page(page, response, "login page")

        if await self._is_logged_in(page):
            log.info("existing session looks valid, skipping login")
            if self._netlog:
                await self._netlog.capture(page, "session-reused")
            await self._refresh_state()
            return

        email_field = await self._first_visible(page, LOGIN_FIELD_SELECTOR)
        password_field = await self._first_visible(page, PASSWORD_FIELD_SELECTOR)
        if email_field is None or password_field is None:
            await self._snapshot(page, "login-unrecognised")
            if self._netlog:
                await self._netlog.capture(page, "login-no-form")
            raise RuntimeError(
                "login page shows neither a usable login form nor a logged-in "
                "marker - selectors likely need recon (RECON-CHECKLIST.md step 1)"
            )

        log.info("logging in as %s", self._email)
        await self._human_mouse_scroll(page)
        await asyncio.sleep(0.2 + random.random() * 0.3)

        await email_field.click()
        await asyncio.sleep(0.1 + random.random() * 0.2)
        await email_field.type(self._email, delay=30 + random.random() * 30)
        await asyncio.sleep(0.2 + random.random() * 0.2)

        # Mouse drift between fields
        try:
            bbox = await password_field.bounding_box()
            if bbox:
                tx = bbox["x"] + random.uniform(5, bbox["width"] - 5)
                ty = bbox["y"] + random.uniform(2, bbox["height"] - 2)
                await page.mouse.move(tx, ty, steps=random.randint(8, 20))
                await asyncio.sleep(0.2 + random.random() * 0.3)
        except Exception:
            pass

        await password_field.click()
        await asyncio.sleep(0.1 + random.random() * 0.2)
        await password_field.type(self._password, delay=30 + random.random() * 30)
        await asyncio.sleep(0.8 + random.random() * 0.5)
        # Try the submit button first; fall back to Enter on the password field
        submit_loc = page.locator(
            'button[type="submit"], input[type="submit"], '
            'button:has-text("Login"), button:has-text("Sign in")'
        )
        btn_count = await submit_loc.count()
        log.debug("login submit: found %d button(s)", btn_count)
        if btn_count > 0:
            btn = submit_loc.first
            # Scroll into view + JS click as fallback if normal click doesn't navigate
            await btn.scroll_into_view_if_needed()
            await asyncio.sleep(0.2)
            await btn.click()
            log.debug("login submit: clicked button")
        else:
            await password_field.press("Enter")
            log.debug("login submit: pressed Enter on password field")
        # Wait up to 30s for the reCAPTCHA verification + login POST + redirect.
        # The button changes to "Verifying..." during invisible CAPTCHA; this
        # can take 10-20s before the actual login POST fires.
        try:
            await page.wait_for_url(
                lambda url: any(
                    p in url for p in ("/my-account", "/manage", "/booking", "/appointments")
                ),
                timeout=30_000,
            )
        except Exception:
            # URL didn't change yet — wait for networkidle then check again
            log.debug("login submit: URL unchanged after 30s, waiting for networkidle")
            await page.wait_for_load_state("networkidle", timeout=15_000)
        if self._netlog:
            await self._netlog.capture(page, "after-login-submit")

        await self._raise_for_page(page, None, "after login submit")
        if not await self._is_logged_in(page):
            raise RuntimeError(
                "login did not stick - check credentials / selectors "
                "(RECON-CHECKLIST.md step 1)"
            )
        await self._save_state()
        log.info("login OK, storage state saved")

        # Pre-navigate to the check URL via SPA routing while the React auth
        # context is fresh — avoids the first poll doing a full page.goto()
        # that would trigger a 401.
        if self._check_url and "manage" in self._check_url.lower():
            await asyncio.sleep(0.5 + random.random() * 0.5)
            await self._spa_navigate(page, self._check_url)
            log.info("pre-navigated to %s after login", self._check_url)

    # --- availability ------------------------------------------------------

    async def _spa_navigate(self, page, url: str):
        """Navigate via SPA routing (click link) to avoid a full page reload.

        A full reload re-runs the React app's auth check from scratch, which
        can get a 401 "Session invalidated for security" even with valid cookies.
        Clicking an internal link keeps the already-authenticated React context
        alive and avoids that re-check.

        Falls back to page.goto() if no matching link is found.
        Returns the Playwright Response when a full goto() was used, or None
        for a SPA link-click (no HTTP response object in that case).
        """
        target_path = url.split(self._base)[-1] if self._base in url else url

        # Already on the target page — no navigation needed
        if target_path and target_path in page.url:
            return None

        # Strategy 1: exact href match
        # Strategy 2: partial href match (contains the path segment)
        # Strategy 3: text-based match ("Manage" for /manage-appointments)
        path_segment = target_path.strip("/").split("/")[0] if target_path else ""
        text_label = path_segment.replace("-", " ").title() if path_segment else ""
        candidates = [
            f'a[href="{target_path}"]',
            f'a[href*="{target_path}"]',
        ]
        if text_label:
            candidates.append(f'a:has-text("{text_label}")')

        for selector in candidates:
            try:
                link = page.locator(selector).first
                if await link.count() > 0 and await link.is_visible():
                    await link.click()
                    await page.wait_for_load_state("networkidle", timeout=20_000)
                    log.debug("SPA-navigated via %s", selector)
                    return None
            except Exception:
                continue

        # Strategy 4: pushState via JS (keeps React router context alive)
        try:
            await page.evaluate(f"""() => {{
                window.history.pushState(null, '', '{target_path}');
                window.dispatchEvent(new PopStateEvent('popstate'));
            }}""")
            await page.wait_for_load_state("networkidle", timeout=15_000)
            if target_path in page.url:
                log.debug("SPA-navigated via pushState for %s", target_path)
                return None
        except Exception:
            pass

        # Last resort: full navigation
        log.warning("SPA nav failed for %s, falling back to page.goto()", target_path)
        return await page.goto(url, wait_until="networkidle", timeout=30_000)

    async def fetch_availability(self) -> dict[str, list[str]]:
        """Return {date: [slot labels]} found via the slot selection modal.

        Flow:
          1. SPA-navigate to /manage-appointments
          2. Click "More actions" > "Continue to slot selection"
          3. Wait for the modal dialog to appear
          4. Check for "No slots available right now" overlay
          5. If no overlay, look for available calendar dates
          6. Close the modal to leave the page clean for the next check
        """
        self._poll_count += 1
        page = await self._get_page()

        await self._human_mouse_scroll(page)

        response = await self._spa_navigate(page, self._check_url)
        if self._netlog:
            await self._netlog.capture(page, "check-page")
        await self._raise_for_page(page, response, "check page")

        if await self._login_form_visible(page):
            raise SessionExpired(
                f"session logged out - check URL showed the login form ({page.url})"
            )

        slots = await self._open_slot_modal_and_check(page)
        if slots and self._netlog:
            await self._netlog.capture(page, "slots-found")
        await self._refresh_state()
        return slots

    async def _open_slot_modal_and_check(self, page) -> dict[str, list[str]]:
        """Open the slot selection modal and check for available slots."""
        DIALOG_SEL = '[role="dialog"][data-state="open"]'

        # If modal is already open from a previous check, close it first
        if await page.locator(DIALOG_SEL).count() > 0:
            close_btn = page.locator(f'{DIALOG_SEL} button:has-text("Close")').first
            if await close_btn.count() > 0:
                await close_btn.click()
                await asyncio.sleep(1)

        # Human-like: scroll and move mouse before interacting
        await self._human_mouse_scroll(page)
        await asyncio.sleep(0.5 + random.random() * 1.0)

        # Click "More actions" dropdown
        more_btn = page.locator('button:has-text("More actions")').first
        try:
            await more_btn.wait_for(state="visible", timeout=10_000)
        except PlaywrightTimeoutError:
            log.warning("'More actions' button not found — page may have changed")
            await self._snapshot(page, "no-more-actions")
            return {}

        # Move mouse to button before clicking
        try:
            bbox = await more_btn.bounding_box()
            if bbox:
                await page.mouse.move(
                    bbox["x"] + random.uniform(5, bbox["width"] - 5),
                    bbox["y"] + random.uniform(2, bbox["height"] - 2),
                    steps=random.randint(8, 20),
                )
                await asyncio.sleep(0.2 + random.random() * 0.3)
        except Exception:
            pass
        await more_btn.click()
        await asyncio.sleep(0.8 + random.random() * 0.5)

        # Click "Continue to slot selection"
        continue_btn = page.locator('text=Continue to slot selection').first
        try:
            await continue_btn.wait_for(state="visible", timeout=5_000)
        except PlaywrightTimeoutError:
            log.warning("'Continue to slot selection' not in dropdown")
            await page.keyboard.press("Escape")
            await self._snapshot(page, "no-continue-btn")
            return {}
        await continue_btn.click()

        # Wait for the dialog to appear
        try:
            await page.locator(DIALOG_SEL).wait_for(state="visible", timeout=15_000)
        except PlaywrightTimeoutError:
            log.warning("slot selection dialog did not appear")
            await self._snapshot(page, "no-dialog")
            return {}
        await asyncio.sleep(2 + random.random())

        if self._netlog:
            await self._netlog.capture(page, "slot-dialog")

        text = await self._content(page)
        slots: dict[str, list[str]] = {}

        if self._match(text, "no_slots"):
            log.info("no-slot signature matched - zero slots available")
        else:
            # Look for available day buttons in the calendar
            day_buttons = page.locator(
                f'{DIALOG_SEL} button[name="day"]:not([disabled]), '
                f'{DIALOG_SEL} td[role="gridcell"] button:not([disabled]):not([aria-disabled="true"]), '
                f'{DIALOG_SEL} [data-day]:not([aria-disabled="true"])'
            )
            count = await day_buttons.count()
            if count > 0:
                log.info("found %d available day(s) in calendar!", count)
                await self._snapshot(page, "slots-available")
                for i in range(count):
                    el = day_buttons.nth(i)
                    label = (await el.inner_text()).strip()
                    date_attr = (
                        await el.get_attribute("data-day")
                        or await el.get_attribute("data-date")
                        or await el.get_attribute("aria-label")
                        or label
                    )
                    slots.setdefault(date_attr, []).append(f"Day {label}")
            else:
                log.warning(
                    "dialog open but no known no-slot text and no day buttons; "
                    "saving snapshot"
                )
                await self._snapshot(page, "empty-unrecognised")

        if not slots:
            await self._close_slot_modal(page, DIALOG_SEL)
        # When slots are found, leave the modal open so the booker can act on it
        return slots

    async def open_slot_modal(self):
        """Open the slot selection modal and return the page. Used by booker."""
        page = await self._get_page()
        DIALOG_SEL = '[role="dialog"][data-state="open"]'
        if await page.locator(DIALOG_SEL).count() > 0:
            return page
        more_btn = page.locator('button:has-text("More actions")').first
        await more_btn.wait_for(state="visible", timeout=10_000)
        await more_btn.click()
        await asyncio.sleep(0.8)
        await page.locator('text=Continue to slot selection').first.click()
        await page.locator(DIALOG_SEL).wait_for(state="visible", timeout=15_000)
        await asyncio.sleep(2)
        return page

    async def close_slot_modal(self):
        """Close the slot selection modal. Used by booker after booking."""
        page = await self._get_page()
        await self._close_slot_modal(page, '[role="dialog"][data-state="open"]')

    async def _close_slot_modal(self, page, dialog_sel: str) -> None:
        """Close the slot selection dialog."""
        try:
            close_btn = page.locator(f'{dialog_sel} button:has-text("Close")').first
            if await close_btn.count() > 0 and await close_btn.is_visible():
                await close_btn.click()
                await asyncio.sleep(0.5)
                return
            await page.keyboard.press("Escape")
            await asyncio.sleep(0.5)
        except Exception:
            pass

    async def _empty_result(self, page) -> dict[str, list[str]]:
        """No slot elements matched - decide what that actually means."""
        if await self._login_form_visible(page):
            raise SessionExpired(
                f"session logged out - check URL showed the login form ({page.url})"
            )
        text = await self._content(page)
        if self._match(text, "no_slots"):
            log.info("no-slot signature matched - zero slots available")
        else:
            log.warning(
                "check page had no slots and no known no-slot signature - the "
                "selector may be stale; saving a snapshot"
            )
            await self._snapshot(page, "empty-unrecognised")
        await self._refresh_state()
        return {}
