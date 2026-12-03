"""Telegram alerts via the official Bot API."""

from __future__ import annotations

import asyncio
import logging

import requests

log = logging.getLogger(__name__)

MAX_MESSAGE_LEN = 4000  # Telegram's hard limit is 4096; longer messages are rejected


def format_alert(account: str | None, lines: list[str], link: str | None = None) -> str:
    head = f"[{account}] NEW SLOTS:" if account else "NEW SLOTS:"
    body = "\n".join(f"- {line}" for line in lines)
    msg = f"{head}\n{body}"
    if link:
        msg += f"\n\nOpen: {link}"
    return msg[:MAX_MESSAGE_LEN]


class TelegramNotifier:
    """Sends to one of two chats.

    `chat_id` is the urgent chat (NEW SLOTS, blocked, rate-limited, a task
    that stopped unexpectedly). `status_chat_id` is for low-urgency noise
    (session warm, backoff/retry notices, startup, heartbeat) so the urgent
    chat isn't drowned out; it falls back to `chat_id` when not configured,
    so a config that never sets it behaves exactly as before.
    """

    def __init__(self, bot_token: str, chat_id: str, status_chat_id: str = ""):
        self.enabled = bool(bot_token and chat_id)
        self._token = bot_token
        self._chat_id = chat_id
        self._status_chat_id = status_chat_id or chat_id
        self._url = (
            f"https://api.telegram.org/bot{bot_token}/sendMessage" if self.enabled else None
        )

    async def send(self, text: str, urgent: bool = True) -> bool:
        """Send one message. Returns False (and logs why) if it was not delivered."""
        text = text[:MAX_MESSAGE_LEN]  # e.g. long Playwright error text in failure alerts
        if not self.enabled:
            log.warning("[telegram disabled] %s", text)
            return False
        chat_id = self._chat_id if urgent else self._status_chat_id
        return await asyncio.to_thread(self._post, text, chat_id)

    def _redact(self, text: str) -> str:
        # requests puts the full URL - bot token included - in its error messages
        return text.replace(self._token, "<bot-token>") if self._token else text

    def _post(self, text: str, chat_id: str) -> bool:
        try:
            resp = requests.post(self._url, json={"chat_id": chat_id, "text": text}, timeout=15)
        except requests.RequestException as exc:
            log.error("[telegram error] %s", self._redact(str(exc)))
            return False
        if not resp.ok:
            try:
                detail = resp.json().get("description", "")
            except ValueError:
                detail = resp.text[:200]
            log.error(
                "[telegram error] HTTP %s: %s - check telegram.bot_token / chat_id "
                "/ status_chat_id",
                resp.status_code,
                self._redact(detail),
            )
            return False
        return True
