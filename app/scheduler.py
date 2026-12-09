"""Background watch loop with a single daily digest.

Checks watched items as often as the provider budget allows. Alerts are **not** sent per
check: once a day (DIGEST_HOUR, default 05:00 local to the container) one email lists every
watched item currently at or below its target price. That keeps inbox noise down and means a
transient dip cannot spam you.

Budget logic: with RATE_LIMIT_RPD lookups per day across N watches, each watch can be checked
roughly RPD/N times per day, so the loop enforces
min_interval = max(WATCH_MIN_INTERVAL, 86400 * N / RPD).
"""
import asyncio
import os
import time
from datetime import datetime, timedelta

from app import store
from app.agent.runner import retrieve_with_browser
from app.config import RATE_LIMIT_RPD
from app.emailer import EmailNotConfigured, digest_body, send_email

CHECK_BATCH = int(os.getenv("WATCH_BATCH", "5"))
MIN_INTERVAL = int(os.getenv("WATCH_MIN_INTERVAL", "300"))
POLL_SECONDS = int(os.getenv("WATCH_POLL_SECONDS", "30"))
DIGEST_HOUR = int(os.getenv("DIGEST_HOUR", "5"))
DIGEST_MINUTE = int(os.getenv("DIGEST_MINUTE", "0"))
DIGEST_ENABLED = os.getenv("DIGEST_ENABLED", "1") == "1"

_task: asyncio.Task | None = None
_last_run: dict = {"at": None, "checked": 0, "errors": 0}


def effective_interval(watch_count: int) -> int:
    """Seconds between checks per watch, given the daily budget."""
    if watch_count <= 0:
        return MIN_INTERVAL
    per_day = max(1, RATE_LIMIT_RPD // watch_count)
    return max(MIN_INTERVAL, int(86400 / per_day))


async def check_watch(watch: dict) -> dict:
    """One price check. Never emails; the digest does that."""
    result = await retrieve_with_browser(
        watch["store"], watch["product"], watch.get("url"),
        cache_get=store.cache_get, cache_put=store.cache_put,
    )
    price = result.get("price")
    status = result.get("failure_type") or ("ok" if result.get("success") else "failed")
    store.record_check(watch["id"], price, status, result.get("error") or "")
    return {"watch_id": watch["id"], "price": price, "status": status,
            "cached": result.get("price_source") == "cache"}


def below_target() -> list[dict]:
    """Watches whose last observed price is at or below their target."""
    out = []
    for w in store.list_watches(active_only=True):
        p = w.get("last_price")
        if p is not None and p <= w["target_price"]:
            out.append({**w, "saving": round(w["target_price"] - p, 2),
                        "pct": round((w["target_price"] - p) / w["target_price"] * 100, 1)})
    out.sort(key=lambda w: w["pct"], reverse=True)
    return out


async def send_digest(force: bool = False) -> dict:
    """Send the daily digest once. Returns what happened (also used by the API)."""
    hits = below_target()
    if not hits:
        store.meta_set("last_digest", datetime.utcnow().date().isoformat())
        return {"sent": False, "reason": "nothing below target", "items": 0}

    recipients = sorted({e for w in hits for e in w["emails"]})
    subject = f"Price watch: {len(hits)} item{'s' if len(hits) != 1 else ''} below target"
    try:
        transport = await send_email(subject, digest_body(hits), recipients)
        ok, detail = True, transport
    except (EmailNotConfigured, Exception) as e:      # noqa: B014
        ok, detail = False, str(e)[:200]

    for w in hits:
        store.record_notification(w["id"], w["product"], w["store"], w["last_price"],
                                  w["target_price"], w["emails"], ok, f"digest: {detail}")
        if ok:
            store.mark_notified(w["id"], w["last_price"])
    store.meta_set("last_digest", datetime.utcnow().date().isoformat())
    return {"sent": ok, "detail": detail, "items": len(hits), "recipients": recipients}


def digest_due(now: datetime | None = None) -> bool:
    now = now or datetime.now()
    today = now.date().isoformat()
    if store.meta_get("last_digest") == today:
        return False
    scheduled = now.replace(hour=DIGEST_HOUR, minute=DIGEST_MINUTE, second=0, microsecond=0)
    return now >= scheduled


def next_digest_at(now: datetime | None = None) -> str:
    now = now or datetime.now()
    scheduled = now.replace(hour=DIGEST_HOUR, minute=DIGEST_MINUTE, second=0, microsecond=0)
    if scheduled <= now:
        scheduled += timedelta(days=1)
    return scheduled.isoformat(timespec="minutes")


async def run_once() -> dict:
    watches = store.list_watches(active_only=True)
    interval = effective_interval(len(watches))
    due = store.due_watches(interval, limit=CHECK_BATCH)
    checked, errors = 0, 0
    for watch in due:
        try:
            await check_watch(watch)
            checked += 1
        except Exception:
            errors += 1
            store.record_check(watch["id"], None, "error", "check failed")
    _last_run.update({"at": int(time.time()), "checked": checked, "errors": errors})

    if DIGEST_ENABLED and digest_due():
        try:
            await send_digest()
        except Exception:
            pass
    return _last_run


async def _loop() -> None:
    while True:
        try:
            await run_once()
        except Exception:
            pass
        await asyncio.sleep(POLL_SECONDS)


def start() -> None:
    global _task
    if os.getenv("SCHEDULER_ENABLED", "1") != "1":
        return
    if _task is None or _task.done():
        _task = asyncio.create_task(_loop())


async def stop() -> None:
    global _task
    if _task:
        _task.cancel()
        try:
            await _task
        except (asyncio.CancelledError, Exception):
            pass
        _task = None


def status() -> dict:
    watches = store.list_watches(active_only=True)
    return {"watches": len(watches), "interval_seconds": effective_interval(len(watches)),
            "last_run": _last_run, "budget_rpd": RATE_LIMIT_RPD,
            "digest_enabled": DIGEST_ENABLED,
            "digest_at": f"{DIGEST_HOUR:02d}:{DIGEST_MINUTE:02d}",
            "next_digest": next_digest_at(),
            "below_target": len(below_target())}
