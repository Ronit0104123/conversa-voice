"""When a campaign may call: pure functions over its CallWindow."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from app.campaigns.models import CallWindow, RetryPolicy


def _local(window: CallWindow, at: datetime) -> datetime:
    if at.tzinfo is None:
        at = at.replace(tzinfo=timezone.utc)
    return at.astimezone(ZoneInfo(window.timezone))


def is_open(window: CallWindow, at: datetime) -> bool:
    local = _local(window, at)
    return local.weekday() in window.days and window.start <= local.time() < window.end


def next_open(window: CallWindow, after: datetime) -> datetime:
    """`after` if the window is open then, otherwise when it next opens (UTC)."""
    if is_open(window, after):
        return after.astimezone(timezone.utc)
    local = _local(window, after)
    zone = ZoneInfo(window.timezone)
    for offset in range(8):
        day = local.date() + timedelta(days=offset)
        if day.weekday() not in window.days:
            continue
        opens = datetime.combine(day, window.start, tzinfo=zone)
        if opens > local:
            return opens.astimezone(timezone.utc)
    raise ValueError("call window never opens")  # unreachable: days is never empty


def retry_at(window: CallWindow, retry: RetryPolicy, now: datetime) -> datetime:
    """When the next attempt may go out: after the retry delay, inside the window."""
    return next_open(window, now + timedelta(minutes=retry.retry_after_minutes))
