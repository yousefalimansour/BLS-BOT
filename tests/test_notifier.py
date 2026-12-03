from bls_bot.notifier import format_alert


def test_format_alert_with_account_and_link():
    msg = format_alert("admin1", ["2026-12-05: 08:50 AM"], "https://example.com/book")
    assert msg.startswith("[admin1] NEW SLOTS:")
    assert "- 2026-12-05: 08:50 AM" in msg
    assert msg.endswith("https://example.com/book")


def test_format_alert_multiple_lines_sorted_style():
    msg = format_alert("admin2", ["d1: s1", "d2: s2, s3"])
    assert "[admin2] NEW SLOTS:" in msg
    assert "- d1: s1" in msg
    assert "- d2: s2, s3" in msg


def test_format_alert_truncates_long_messages():
    msg = format_alert("a", ["x" * 5000])
    assert len(msg) <= 4000


def test_format_alert_without_account():
    msg = format_alert(None, ["d1: s1"])
    assert msg.startswith("NEW SLOTS:")


# --- TelegramNotifier delivery (requests.post mocked; no network) ---------

import asyncio  # noqa: E402
import logging  # noqa: E402

import requests  # noqa: E402

from bls_bot import notifier as notifier_mod  # noqa: E402
from bls_bot.notifier import TelegramNotifier  # noqa: E402

TOKEN = "123456:SECRET-token"


class FakeResp:
    def __init__(self, status, payload):
        self.status_code = status
        self.ok = 200 <= status < 300
        self._payload = payload
        self.text = str(payload)

    def json(self):
        return self._payload


def _patch_post(monkeypatch, fn):
    calls = []

    def fake_post(url, json, timeout):
        calls.append(json)
        return fn(url)

    monkeypatch.setattr(notifier_mod.requests, "post", fake_post)
    return calls


def test_send_success_returns_true(monkeypatch):
    calls = _patch_post(monkeypatch, lambda url: FakeResp(200, {"ok": True}))
    assert asyncio.run(TelegramNotifier(TOKEN, "42").send("hi")) is True
    assert calls == [{"chat_id": "42", "text": "hi"}]


def test_send_rejected_by_telegram_is_logged_not_silent(monkeypatch, caplog):
    _patch_post(
        monkeypatch,
        lambda url: FakeResp(400, {"ok": False, "description": "Bad Request: chat not found"}),
    )
    with caplog.at_level(logging.ERROR):
        assert asyncio.run(TelegramNotifier(TOKEN, "42").send("hi")) is False
    assert "chat not found" in caplog.text
    assert "HTTP 400" in caplog.text


def test_network_error_does_not_leak_token(monkeypatch, caplog):
    def boom(url):
        raise requests.ConnectionError(f"Max retries exceeded with url: {url}")

    _patch_post(monkeypatch, boom)
    with caplog.at_level(logging.ERROR):
        assert asyncio.run(TelegramNotifier(TOKEN, "42").send("hi")) is False
    assert TOKEN not in caplog.text
    assert "<bot-token>" in caplog.text


def test_long_message_truncated_before_sending(monkeypatch):
    calls = _patch_post(monkeypatch, lambda url: FakeResp(200, {"ok": True}))
    asyncio.run(TelegramNotifier(TOKEN, "42").send("x" * 10_000))
    assert len(calls[0]["text"]) <= 4000  # Telegram rejects > 4096


def test_disabled_notifier_logs_instead_of_sending(monkeypatch, caplog):
    calls = _patch_post(monkeypatch, lambda url: FakeResp(200, {"ok": True}))
    with caplog.at_level(logging.WARNING):
        assert asyncio.run(TelegramNotifier("", "").send("alert text")) is False
    assert calls == []
    assert "alert text" in caplog.text


# --- urgent vs. status chat routing ---------------------------------------


def test_urgent_message_goes_to_main_chat_id(monkeypatch):
    calls = _patch_post(monkeypatch, lambda url: FakeResp(200, {"ok": True}))
    n = TelegramNotifier(TOKEN, "42", status_chat_id="99")
    assert asyncio.run(n.send("hi", urgent=True)) is True
    assert calls == [{"chat_id": "42", "text": "hi"}]


def test_status_message_goes_to_status_chat_id_when_configured(monkeypatch):
    calls = _patch_post(monkeypatch, lambda url: FakeResp(200, {"ok": True}))
    n = TelegramNotifier(TOKEN, "42", status_chat_id="99")
    assert asyncio.run(n.send("hi", urgent=False)) is True
    assert calls == [{"chat_id": "99", "text": "hi"}]


def test_status_message_falls_back_to_main_chat_when_not_configured(monkeypatch):
    calls = _patch_post(monkeypatch, lambda url: FakeResp(200, {"ok": True}))
    n = TelegramNotifier(TOKEN, "42")  # no status_chat_id given
    assert asyncio.run(n.send("hi", urgent=False)) is True
    assert calls == [{"chat_id": "42", "text": "hi"}]


def test_send_defaults_to_urgent(monkeypatch):
    # callers that predate the urgent parameter still reach the main chat
    calls = _patch_post(monkeypatch, lambda url: FakeResp(200, {"ok": True}))
    n = TelegramNotifier(TOKEN, "42", status_chat_id="99")
    asyncio.run(n.send("hi"))
    assert calls == [{"chat_id": "42", "text": "hi"}]
