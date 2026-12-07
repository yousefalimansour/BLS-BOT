"""Polite pacing helpers: randomized, human-ish delays - never a metronome.

These keep request spacing irregular and modest (courtesy + ban-risk
reduction through restraint). They are not an impersonation layer.
"""

from __future__ import annotations

import asyncio
import random


def jittered_delay(min_seconds: float, max_seconds: float) -> float:
    return random.uniform(min_seconds, max_seconds)


async def human_sleep(min_seconds: float, max_seconds: float) -> float:
    """Await a randomized pause; returns the actual duration slept."""
    delay = jittered_delay(min_seconds, max_seconds)
    await asyncio.sleep(delay)
    return delay


async def brief_pause(low: float = 0.5, high: float = 1.5) -> None:
    """Short pause after acting on a finding - no machine-gun follow-ups."""
    await asyncio.sleep(random.uniform(low, high))
