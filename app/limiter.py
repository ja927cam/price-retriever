"""Client-side budget for provider free tiers.

Purpose: stay inside a provider's published limits instead of discovering them as 429s.
Two budgets are tracked — a sliding one-minute window and a per-day counter.

`check()` peeks without consuming, so a caller can fail fast before doing expensive work
(fetching a page). `acquire()` consumes one unit and must be called immediately before every
actual model invocation, including fallback attempts.

In-process only: with N workers each gets its own budget, so divide accordingly.
"""
import asyncio
import time


class FreeTierLimiter:
    def __init__(self, rpm: int, rpd: int):
        self.rpm = rpm
        self.rpd = rpd
        self._minute: list[float] = []
        self._day = ""
        self._day_count = 0
        self._lock = asyncio.Lock()

    def _roll(self, now: float) -> None:
        today = time.strftime("%Y-%m-%d", time.gmtime(now))
        if today != self._day:
            self._day, self._day_count = today, 0
        self._minute = [t for t in self._minute if now - t < 60]

    def _reason(self, now: float) -> str | None:
        self._roll(now)
        if len(self._minute) >= self.rpm:
            wait = int(60 - (now - self._minute[0])) + 1
            return f"minute limit reached ({self.rpm}/min); retry in ~{wait}s"
        if self._day_count >= self.rpd:
            return f"daily limit reached ({self.rpd}/day); resets at 00:00 UTC"
        return None

    async def check(self) -> str | None:
        async with self._lock:
            return self._reason(time.time())

    async def acquire(self) -> str | None:
        async with self._lock:
            now = time.time()
            reason = self._reason(now)
            if reason:
                return reason
            self._minute.append(now)
            self._day_count += 1
            return None

    def snapshot(self) -> dict:
        now = time.time()
        self._roll(now)
        return {"used_this_minute": len(self._minute), "rpm": self.rpm,
                "used_today": self._day_count, "rpd": self.rpd}
