"""Free-tier budget behaviour: peeking does not consume, acquiring does, and exhaustion is
reported as a typed reason rather than an exception."""
import asyncio
import sys

sys.path.insert(0, ".")
from app.limiter import FreeTierLimiter


def test_peek_does_not_consume():
    lim = FreeTierLimiter(rpm=2, rpd=10)

    async def run():
        for _ in range(5):
            assert await lim.check() is None
        assert lim.snapshot()["used_this_minute"] == 0
        assert lim.snapshot()["used_today"] == 0

    asyncio.run(run())


def test_minute_limit_then_resets():
    lim = FreeTierLimiter(rpm=2, rpd=10)

    async def run():
        assert await lim.acquire() is None
        assert await lim.acquire() is None
        reason = await lim.check()
        assert reason and "minute limit" in reason
        # pretend a minute has passed
        lim._minute = [t - 61 for t in lim._minute]
        assert await lim.check() is None

    asyncio.run(run())


def test_daily_limit():
    lim = FreeTierLimiter(rpm=100, rpd=3)

    async def run():
        for _ in range(3):
            assert await lim.acquire() is None
        reason = await lim.acquire()
        assert reason and "daily limit" in reason

    asyncio.run(run())


def test_day_rollover_resets_counter():
    lim = FreeTierLimiter(rpm=100, rpd=2)

    async def run():
        await lim.acquire()
        await lim.acquire()
        assert "daily limit" in (await lim.check() or "")
        lim._day = "1999-01-01"  # force a rollover
        assert await lim.check() is None

    asyncio.run(run())
