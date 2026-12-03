"""poll_account loop with a fake site session - no browser, no network."""

import asyncio
from types import SimpleNamespace

import pytest

from bls_bot import poller
from bls_bot.bls_site import ChallengeDetected, RateLimited, SessionExpired, SiteBlocked, SiteOverloaded


class FakeNotifier:
    def __init__(self):
        self.sent: list[str] = []
        self.urgent: list[bool] = []

    async def send(self, text: str, urgent: bool = True) -> bool:
        self.sent.append(text)
        self.urgent.append(urgent)
        return True


def _cfg():
    settings = SimpleNamespace(
        min_interval_seconds=0,
        max_interval_seconds=0,
        backoff_initial_seconds=0.01,
        backoff_max_seconds=0.02,
        overloaded_retry_seconds=0.01,
        max_consecutive_challenges=3,
        stealth=False,
        browser_channel="",
    )
    return SimpleNamespace(
        settings=settings,
        site=SimpleNamespace(check_url="https://check"),
        signatures={},
        booking=SimpleNamespace(enabled=False),
    )


def _run(monkeypatch, tmp_path, script):
    """Run poll_account until `script` (fetch results or exceptions) is exhausted."""
    stop = asyncio.Event()
    calls = {"logins": 0, "contexts": 0}
    steps = list(script)

    class FakeSession:
        def __init__(self, *args, **kwargs):
            pass

        async def ensure_logged_in(self):
            calls["logins"] += 1

        async def fetch_availability(self):
            if not steps:
                stop.set()
                return {}
            step = steps.pop(0)
            if isinstance(step, Exception):
                raise step
            return step

        async def close(self):
            pass

    async def fake_context(browser, path, **kwargs):
        calls["contexts"] += 1
        return object()

    async def no_sleep(*args, **kwargs):
        await asyncio.sleep(0)

    monkeypatch.setattr(poller, "SiteSession", FakeSession)
    monkeypatch.setattr(poller, "open_account_context", fake_context)
    monkeypatch.setattr(poller, "human_sleep", no_sleep)
    monkeypatch.setattr(poller, "brief_pause", no_sleep)

    notifier = FakeNotifier()
    account = SimpleNamespace(name="admin1", email="a@example.com", password="pw")
    asyncio.run(
        asyncio.wait_for(
            poller.poll_account(_cfg(), account, None, notifier, stop, tmp_path), timeout=10
        )
    )
    return notifier, calls


def _new_slot_alerts(sent):
    return [m for m in sent if "NEW SLOTS" in m]


def test_empty_polls_never_alert(monkeypatch, tmp_path):
    notifier, _ = _run(monkeypatch, tmp_path, [{}, {}, {}])
    assert _new_slot_alerts(notifier.sent) == []
    assert notifier.sent == ["[admin1] monitor running - session warm."]


def test_session_warm_message_is_not_urgent(monkeypatch, tmp_path):
    notifier, _ = _run(monkeypatch, tmp_path, [{}])
    assert notifier.urgent == [False]


def test_new_slots_alert_once_not_every_poll_and_is_urgent(monkeypatch, tmp_path):
    slots = {"2026-12-05": ["08:50 AM"]}
    notifier, _ = _run(monkeypatch, tmp_path, [{}, slots, slots, {}, slots])
    alerts = _new_slot_alerts(notifier.sent)
    assert len(alerts) == 1
    assert "2026-12-05: 08:50 AM" in alerts[0]
    assert "Open: https://check" in alerts[0]
    assert notifier.urgent[notifier.sent.index(alerts[0])] is True


def test_logged_out_alerts_and_rebuilds_session(monkeypatch, tmp_path):
    notifier, calls = _run(monkeypatch, tmp_path, [{}, SessionExpired("session logged out"), {}])
    assert any("session expired" in m and "logged out" in m for m in notifier.sent)
    assert calls["contexts"] == 2 and calls["logins"] == 2  # fresh context + login check
    assert _new_slot_alerts(notifier.sent) == []


def test_challenge_alerts_and_backs_off_without_rebuild(monkeypatch, tmp_path):
    notifier, calls = _run(monkeypatch, tmp_path, [ChallengeDetected("x"), {}])
    assert any(f"{ChallengeDetected.label} (#1)" in m for m in notifier.sent)
    assert calls["contexts"] == 1  # one challenge < max_consecutive_challenges


def test_repeated_challenges_force_one_relogin(monkeypatch, tmp_path):
    script = [ChallengeDetected("x")] * 3 + [{}]
    notifier, calls = _run(monkeypatch, tmp_path, script)
    assert sum(ChallengeDetected.label in m for m in notifier.sent) == 3
    assert calls["contexts"] == 2


def test_rate_limited_is_urgent_and_never_forces_a_relogin(monkeypatch, tmp_path):
    script = [RateLimited("slow down")] * 10 + [{}]
    notifier, calls = _run(monkeypatch, tmp_path, script)
    assert sum(RateLimited.label in m for m in notifier.sent) == 10
    assert all(notifier.urgent[i] for i, m in enumerate(notifier.sent) if RateLimited.label in m)
    assert calls["contexts"] == 1  # RateLimited.escalate is False: never forces a fresh login


def test_site_blocked_is_urgent_and_never_forces_a_relogin(monkeypatch, tmp_path):
    script = [SiteBlocked("flagged")] * 10 + [{}]
    notifier, calls = _run(monkeypatch, tmp_path, script)
    assert sum(SiteBlocked.label in m for m in notifier.sent) == 10
    assert all(notifier.urgent[i] for i, m in enumerate(notifier.sent) if SiteBlocked.label in m)
    assert calls["contexts"] == 1


def test_overloaded_is_quiet_no_alert_no_rebuild(monkeypatch, tmp_path):
    script = [SiteOverloaded("busy")] * 5 + [{}]
    notifier, calls = _run(monkeypatch, tmp_path, script)
    assert notifier.sent == ["[admin1] monitor running - session warm."]  # no overload noise at all
    assert calls["contexts"] == 1


@pytest.mark.parametrize("exc", [RuntimeError("boom"), TimeoutError("slow")])
def test_generic_failure_alerts_not_urgently_and_recovers(monkeypatch, tmp_path, exc):
    slots = {"d1": ["s1"]}
    notifier, calls = _run(monkeypatch, tmp_path, [exc, slots])
    assert any("poll failed" in m for m in notifier.sent)
    assert notifier.urgent[notifier.sent.index(next(m for m in notifier.sent if "poll failed" in m))] is False
    assert len(_new_slot_alerts(notifier.sent)) == 1  # recovered and still alerts afterwards
    assert calls["contexts"] == 2


def test_slot_history_is_updated_on_success_but_not_on_failure(monkeypatch, tmp_path):
    slots = {"2026-12-05": ["08:50 AM"]}
    _run(monkeypatch, tmp_path, [SessionExpired("x"), slots, {}])
    history_file = tmp_path / "admin1" / "slot_history.jsonl"
    # the slot appeared then disappeared on a GOOD poll -> exactly one lifetime record
    assert history_file.exists()
    assert len(history_file.read_text().splitlines()) == 1
