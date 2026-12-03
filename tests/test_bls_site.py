"""SiteSession against a local fake portal (tests/conftest.py) - never the live site.

These need Chromium (`playwright install chromium`); they skip without it.
"""

from pathlib import Path
from types import SimpleNamespace

import pytest

from conftest import FIXTURES, site_cfg_for

from bls_bot.bls_site import (
    ChallengeDetected,
    RateLimited,
    SessionExpired,
    SiteBlocked,
    SiteOverloaded,
    SiteSession,
)


async def _session(browser, portal, state_path, password="pw", storage_state=None, **cfg):
    kwargs = {"storage_state": str(storage_state)} if storage_state else {}
    context = await browser.new_context(**kwargs)
    return SiteSession(context, site_cfg_for(portal, **cfg), "a@example.com", password, state_path)


# --- login --------------------------------------------------------------


def test_login_saves_state_and_is_reused(fake_portal, run_in_browser, tmp_path):
    st = tmp_path / "storage_state.json"

    async def flow(browser):
        s1 = await _session(browser, fake_portal, st)
        await s1.ensure_logged_in()
        await s1.close()
        assert st.exists()
        assert fake_portal.login_posts == 1
        # second run with the saved state: no new login attempt
        s2 = await _session(browser, fake_portal, st, storage_state=st)
        await s2.ensure_logged_in()
        await s2.close()

    run_in_browser(flow)
    assert fake_portal.login_posts == 1


def test_login_skips_hidden_decoy_fields(fake_portal, run_in_browser, tmp_path):
    """The fake login page has a hidden decoy email/password pair before the
    real, visible one (conftest.LOGIN_FORM) - like BLS "Global" login pages
    carry several hidden copies (docs/REPOS.md). A naive `.first` lands on
    the hidden decoy and either times out filling it or never reports the
    form as visible; the real code must scan past it (P0-1)."""
    st = tmp_path / "storage_state.json"

    async def flow(browser):
        s = await _session(browser, fake_portal, st)
        try:
            await s.ensure_logged_in()  # must not raise/hang on the hidden decoy
        finally:
            await s.close()

    run_in_browser(flow)
    assert st.exists()
    assert fake_portal.login_posts == 1  # posted the real form, not the decoy


def test_wrong_password_fails_loud_and_saves_nothing(fake_portal, run_in_browser, tmp_path):
    st = tmp_path / "storage_state.json"

    async def flow(browser):
        s = await _session(browser, fake_portal, st, password="wrong")
        try:
            with pytest.raises(RuntimeError, match="login did not stick"):
                await s.ensure_logged_in()
        finally:
            await s.close()

    run_in_browser(flow)
    assert not st.exists()


def test_blocked_page_on_login_raises(fake_portal, run_in_browser, tmp_path):
    fake_portal.login_extra_html = "<p>Unusual activity detected - Requires verification.</p>"
    st = tmp_path / "storage_state.json"

    async def flow(browser):
        s = await _session(browser, fake_portal, st)
        try:
            with pytest.raises(SiteBlocked):
                await s.ensure_logged_in()
        finally:
            await s.close()

    run_in_browser(flow)
    assert not st.exists()


# --- logged-in detection (direct helper tests; no HTTP needed) ----------


def _dummy_session(**cfg_overrides) -> SiteSession:
    cfg = SimpleNamespace(
        base_url="http://x", login_path="/login", check_url="http://x/c",
        slot_selector=".s", date_attribute="data-date", logged_in_selector="",
    )
    for k, v in cfg_overrides.items():
        setattr(cfg, k, v)
    return SiteSession(None, cfg, "a@b.c", "pw", Path("unused.json"))


def test_absence_heuristic_is_fooled_by_an_unrecognised_page(run_in_browser):
    """Documents the fallback's known blind spot: a page with no visible
    login form (e.g. an error/suspension page) looks "logged in" when there
    is no positive marker configured. This is exactly what logged_in_selector
    (P0-4) fixes - see the next test."""
    session = _dummy_session()  # logged_in_selector="" -> absence-only heuristic

    async def flow(browser):
        page = await (await browser.new_context()).new_page()
        await page.set_content("<html><body><p>Account suspended - contact support</p></body></html>")
        return await session._is_logged_in(page)

    assert run_in_browser(flow) is True  # the blind spot


def test_logged_in_selector_overrides_the_absence_heuristic(run_in_browser):
    session = _dummy_session(logged_in_selector="#logout")

    async def flow(browser):
        page = await (await browser.new_context()).new_page()
        await page.set_content("<html><body><p>Account suspended - contact support</p></body></html>")
        not_logged_in = await session._is_logged_in(page)
        await page.set_content("<html><body><a id='logout'>Logout</a></body></html>")
        logged_in = await session._is_logged_in(page)
        return not_logged_in, logged_in

    not_logged_in, logged_in = run_in_browser(flow)
    assert not_logged_in is False  # marker absent -> correctly NOT logged in
    assert logged_in is True


# --- fetch_availability: slots / empty / signatures ----------------------


def test_fetch_parses_available_slots_only(fake_portal, run_in_browser, tmp_path):
    st = tmp_path / "storage_state.json"

    async def flow(browser):
        s = await _session(browser, fake_portal, st)
        await s.ensure_logged_in()
        try:
            return await s.fetch_availability()
        finally:
            await s.close()

    slots = run_in_browser(flow)
    assert slots == {
        "2026-12-05": ["08:50 AM Normal", "09:10 AM Premium"],
        "2026-12-07": ["11:30 AM Normal"],
    }


def test_fetch_empty_page_returns_empty_and_no_snapshot(fake_portal, run_in_browser, tmp_path):
    fake_portal.appointments_html = (FIXTURES / "appointments_empty.html").read_text("utf-8")
    st = tmp_path / "storage_state.json"

    async def flow(browser):
        s = await _session(browser, fake_portal, st)
        await s.ensure_logged_in()
        try:
            return await s.fetch_availability()
        finally:
            await s.close()

    assert run_in_browser(flow) == {}
    assert not (tmp_path / "snapshots").exists()  # recognised no-slot text -> no snapshot noise


def test_fetch_real_no_slot_text_returns_empty(fake_portal, run_in_browser, tmp_path):
    """The confirmed real Mauritania portal text (2026-12-02 screenshot)."""
    fake_portal.appointments_html = (
        "<html><body><p>No slots available right now</p>"
        "<p>We've saved your appointment details. New slots are added regularly.</p>"
        "</body></html>"
    )
    st = tmp_path / "storage_state.json"

    async def flow(browser):
        s = await _session(browser, fake_portal, st)
        await s.ensure_logged_in()
        try:
            return await s.fetch_availability()
        finally:
            await s.close()

    assert run_in_browser(flow) == {}
    assert not (tmp_path / "snapshots").exists()


def test_unrecognised_empty_page_is_logged_and_snapshotted(fake_portal, run_in_browser, tmp_path):
    """A page with no slots and no known no-slot signature likely means the
    selector or page changed - this must be visible, never a silent {}."""
    fake_portal.appointments_html = "<html><body><p>Something we have never seen before</p></body></html>"
    st = tmp_path / "storage_state.json"

    async def flow(browser):
        s = await _session(browser, fake_portal, st)
        await s.ensure_logged_in()
        try:
            return await s.fetch_availability()
        finally:
            await s.close()

    assert run_in_browser(flow) == {}
    snaps = list((tmp_path / "snapshots").glob("empty-unrecognised-*.html"))
    assert len(snaps) == 1
    pngs = list((tmp_path / "snapshots").glob("empty-unrecognised-*.png"))
    assert len(pngs) == 1


def test_fetch_when_logged_out_raises_not_empty(fake_portal, run_in_browser, tmp_path):
    """A dead session must never look like 'no slots' (was: silently returned {})."""

    async def flow(browser):
        s = await _session(browser, fake_portal, tmp_path / "storage_state.json")
        try:
            with pytest.raises(SessionExpired, match="logged out"):
                await s.fetch_availability()  # never logged in -> bounced to /login
        finally:
            await s.close()

    run_in_browser(flow)


def test_session_expired_is_a_runtime_error():
    # legacy call sites using a generic `except RuntimeError` still catch it
    assert issubclass(SessionExpired, RuntimeError)


def test_needs_human_signature_raises_challenge_detected(fake_portal, run_in_browser, tmp_path):
    fake_portal.appointments_html = "<html><body><p>Please select all boxes</p></body></html>"
    st = tmp_path / "storage_state.json"

    async def flow(browser):
        s = await _session(browser, fake_portal, st)
        await s.ensure_logged_in()
        try:
            with pytest.raises(ChallengeDetected):
                await s.fetch_availability()
        finally:
            await s.close()

    run_in_browser(flow)


def test_real_block_signature_raises_site_blocked(fake_portal, run_in_browser, tmp_path):
    """The actual Cloudflare block text seen on the live Mauritania portal
    (2026-12-02): 'Unusual activity detected ... Reference: BLS-SEC-014'."""
    fake_portal.appointments_html = (
        "<html><body><p>Unusual activity detected - Requires verification.</p>"
        "<p>Reference: BLS-SEC-014</p></body></html>"
    )
    st = tmp_path / "storage_state.json"

    async def flow(browser):
        s = await _session(browser, fake_portal, st)
        await s.ensure_logged_in()
        try:
            with pytest.raises(SiteBlocked):
                await s.fetch_availability()
        finally:
            await s.close()

    run_in_browser(flow)


def test_403_status_raises_site_blocked_even_without_matching_text(fake_portal, run_in_browser, tmp_path):
    fake_portal.appointments_status = 403
    fake_portal.appointments_html = "<html><body>forbidden</body></html>"
    st = tmp_path / "storage_state.json"

    async def flow(browser):
        s = await _session(browser, fake_portal, st)
        await s.ensure_logged_in()
        try:
            with pytest.raises(SiteBlocked):
                await s.fetch_availability()
        finally:
            await s.close()

    run_in_browser(flow)


def test_rate_limited_detected_by_status_and_text(fake_portal, run_in_browser, tmp_path):
    fake_portal.appointments_status = 429
    fake_portal.appointments_html = "<html><body>Too Many Requests</body></html>"
    st = tmp_path / "storage_state.json"

    async def flow(browser):
        s = await _session(browser, fake_portal, st)
        await s.ensure_logged_in()
        try:
            with pytest.raises(RateLimited):
                await s.fetch_availability()
        finally:
            await s.close()

    run_in_browser(flow)


def test_overloaded_detected_by_5xx_status_alone(fake_portal, run_in_browser, tmp_path):
    fake_portal.appointments_status = 503
    fake_portal.appointments_html = "<html><body>oops</body></html>"
    st = tmp_path / "storage_state.json"

    async def flow(browser):
        s = await _session(browser, fake_portal, st)
        await s.ensure_logged_in()
        try:
            with pytest.raises(SiteOverloaded):
                await s.fetch_availability()
        finally:
            await s.close()

    run_in_browser(flow)


def test_overloaded_detected_by_text_even_with_200(fake_portal, run_in_browser, tmp_path):
    fake_portal.appointments_html = "<html><body>Application Temporarily Unavailable</body></html>"
    st = tmp_path / "storage_state.json"

    async def flow(browser):
        s = await _session(browser, fake_portal, st)
        await s.ensure_logged_in()
        try:
            with pytest.raises(SiteOverloaded):
                await s.fetch_availability()
        finally:
            await s.close()

    run_in_browser(flow)


def test_overloaded_problem_is_quiet_and_not_alerted():
    # poller.py relies on these flags to skip the alert and the long backoff
    assert SiteOverloaded.alert is False
    assert SiteOverloaded.quiet is True


def test_blocked_and_rate_limited_are_urgent_and_never_force_a_relogin():
    # poller.py relies on these flags: urgent chat, but don't spend a login
    # attempt while the site is actively blocking/rate-limiting us
    assert SiteBlocked.urgent is True and SiteBlocked.escalate is False
    assert RateLimited.urgent is True and RateLimited.escalate is False
