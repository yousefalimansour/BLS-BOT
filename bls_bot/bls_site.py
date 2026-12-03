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
        if netlog:
            netlog.attach(context)

    async def close(self) -> None:
        try:
            await self._context.close()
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
        """Open the login page; log in only if the stored session is not valid."""
        page = await self._context.new_page()
        try:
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
            await email_field.fill(self._email)
            await password_field.fill(self._password)
            await asyncio.sleep(1.0 + random.random())  # small human-ish pause
            await page.locator(
                'button[type="submit"], input[type="submit"], '
                'button:has-text("login"), button:has-text("sign in")'
            ).first.click()
            await page.wait_for_load_state("networkidle")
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
        finally:
            await page.close()

    # --- availability ------------------------------------------------------

    async def fetch_availability(self) -> dict[str, list[str]]:
        """Return {date: [slot labels]} found on the configured check page.

        Outcomes:
          - {date: [...]}   slots are showing
          - {}              page loaded, zero slots (matched no-slot signature,
                            or an unrecognised empty page - logged + snapshotted
                            so a stale selector is never silently a "no slots")
          - raises          SessionExpired / ChallengeDetected / SiteBlocked /
                            RateLimited / SiteOverloaded per _raise_for_page
        An empty page never produces a NEW SLOTS alert.
        """
        page = await self._context.new_page()
        try:
            response = await page.goto(
                self._check_url, wait_until="networkidle", timeout=30_000
            )
            if self._netlog:
                await self._netlog.capture(page, "check-page")
            await self._raise_for_page(page, response, "check page")

            try:
                await page.wait_for_selector(self._slot_selector, timeout=10_000)
            except PlaywrightTimeoutError:
                return await self._empty_result(page)

            slots: dict[str, list[str]] = {}
            for el in await page.locator(self._slot_selector).all():
                date = await el.get_attribute(self._date_attribute)
                label = (await el.inner_text()).strip().replace("\n", " ")
                if not date:
                    date = label[:32]
                if date:
                    slots.setdefault(date, []).append(label)
            if slots and self._netlog:
                await self._netlog.capture(page, "slots-found")
            await self._refresh_state()
            return slots
        finally:
            await page.close()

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
