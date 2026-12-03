"""Supervisor helpers: dead-task alert + honest heartbeat. No browser needed."""

import asyncio

from bls_bot.orchestrator import heartbeat_text, watch_task


class FakeNotifier:
    def __init__(self):
        self.sent: list[str] = []

    async def send(self, text: str) -> bool:
        self.sent.append(text)
        return True


async def _crash():
    raise OSError("disk full")


async def _forever():
    await asyncio.Event().wait()


def test_crashed_task_alerts_once():
    async def main():
        notifier, stop, pending = FakeNotifier(), asyncio.Event(), set()
        t = asyncio.create_task(_crash(), name="poll:admin1")
        watch_task(t, notifier, stop, pending)
        await asyncio.gather(t, return_exceptions=True)
        for _ in range(5):
            await asyncio.sleep(0)
        return notifier.sent

    sent = asyncio.run(main())
    assert len(sent) == 1
    assert "[admin1] monitor task STOPPED unexpectedly" in sent[0]
    assert "disk full" in sent[0]


def test_shutdown_cancellation_does_not_alert():
    async def main():
        notifier, stop, pending = FakeNotifier(), asyncio.Event(), set()
        t = asyncio.create_task(_forever(), name="poll:admin1")
        watch_task(t, notifier, stop, pending)
        await asyncio.sleep(0)
        stop.set()
        t.cancel()
        await asyncio.gather(t, return_exceptions=True)
        await asyncio.sleep(0)
        return notifier.sent

    assert asyncio.run(main()) == []


def test_heartbeat_reports_dead_accounts():
    async def main():
        alive = asyncio.create_task(_forever(), name="poll:admin1")
        dead = asyncio.create_task(_crash(), name="poll:admin2")
        await asyncio.gather(dead, return_exceptions=True)
        text = heartbeat_text([alive, dead], 6.04)
        healthy = heartbeat_text([alive], 6.04)
        alive.cancel()
        await asyncio.gather(alive, return_exceptions=True)
        return text, healthy

    text, healthy = asyncio.run(main())
    assert "1/2 account task(s) running" in text
    assert "STOPPED: admin2" in text
    assert healthy == "heartbeat: bls-bot alive - 1/1 account task(s) running, uptime 6.0h"
