import asyncio

from bls_bot.humanize import human_sleep, jittered_delay


def test_jittered_delay_within_bounds():
    lo, hi = 45.0, 90.0
    for _ in range(200):
        d = jittered_delay(lo, hi)
        assert lo <= d <= hi


def test_jittered_delay_not_constant():
    lo, hi = 45.0, 90.0
    values = {round(jittered_delay(lo, hi), 1) for _ in range(50)}
    assert len(values) > 10  # real jitter, not a metronome


def test_human_sleep_returns_actual_duration():
    d = asyncio.run(human_sleep(0.01, 0.02))
    assert 0.01 <= d <= 0.05  # small slack for scheduler rounding
