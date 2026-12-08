from datetime import datetime, time, timedelta, timezone

import pytest
from pydantic import ValidationError

from app.campaigns import policy, schedule
from app.campaigns.models import CallWindow, CampaignSettings, RetryPolicy

IST = timezone(timedelta(hours=5, minutes=30))
WINDOW = CallWindow()  # Mon–Sat, 10:00–19:00 Asia/Kolkata


def ist(*args) -> datetime:
    return datetime(*args, tzinfo=IST)


def test_window_defaults_and_validation():
    assert WINDOW.days == [0, 1, 2, 3, 4, 5] and WINDOW.start == time(10) and WINDOW.end == time(19)
    assert CallWindow(days=[5, 1, 1]).days == [1, 5]
    for bad in ({"start": "19:00", "end": "10:00"}, {"days": []}, {"days": [7]}, {"timezone": "Mars/Base"}):
        with pytest.raises(ValidationError):
            CallWindow(**bad)
    with pytest.raises(ValidationError):
        RetryPolicy(max_attempts=0)
    with pytest.raises(ValidationError):
        CampaignSettings(max_concurrent_calls=0)


def test_is_open():
    assert schedule.is_open(WINDOW, ist(2026, 12, 7, 10, 0))  # Monday 10:00
    assert schedule.is_open(WINDOW, ist(2026, 12, 7, 18, 59))
    assert not schedule.is_open(WINDOW, ist(2026, 12, 7, 19, 0))  # end is exclusive
    assert not schedule.is_open(WINDOW, ist(2026, 12, 7, 9, 59))
    assert not schedule.is_open(WINDOW, ist(2026, 12, 13, 12, 0))  # Sunday
    # UTC input is converted: 05:00 UTC = 10:30 IST.
    assert schedule.is_open(WINDOW, datetime(2026, 12, 7, 5, 0, tzinfo=timezone.utc))
    assert schedule.is_open(WINDOW, datetime(2026, 12, 7, 5, 0))  # naive = UTC


def test_next_open():
    inside = ist(2026, 12, 7, 12, 0)
    assert schedule.next_open(WINDOW, inside) == inside
    assert schedule.next_open(WINDOW, ist(2026, 12, 7, 8, 0)) == ist(2026, 12, 7, 10, 0)  # later today
    assert schedule.next_open(WINDOW, ist(2026, 12, 7, 20, 0)) == ist(2026, 12, 8, 10, 0)  # tomorrow
    assert schedule.next_open(WINDOW, ist(2026, 12, 12, 19, 30)) == ist(2026, 12, 14, 10, 0)  # Sat night → Mon
    assert schedule.next_open(WINDOW, ist(2026, 12, 7, 8, 0)).tzinfo == timezone.utc
    sundays = CallWindow(days=[6], start="09:00", end="10:00")
    assert schedule.next_open(sundays, ist(2026, 12, 13, 9, 30)) == ist(2026, 12, 13, 9, 30)
    assert schedule.next_open(sundays, ist(2026, 12, 13, 10, 0)) == ist(2026, 12, 20, 9, 0)


def test_retry_at_respects_the_window():
    retry = RetryPolicy(retry_after_minutes=60)
    assert schedule.retry_at(WINDOW, retry, ist(2026, 12, 7, 12, 0)) == ist(2026, 12, 7, 13, 0)
    assert schedule.retry_at(WINDOW, retry, ist(2026, 12, 7, 18, 30)) == ist(2026, 12, 8, 10, 0)


def test_result_from_call():
    assert policy.result_from_call("completed", 3) == "completed"
    assert policy.result_from_call("tool_used", 2) == "completed"
    assert policy.result_from_call("abandoned", 0) == "no_conversation"
    assert policy.result_from_call("idle_timeout", 0) == "no_conversation"
    assert policy.result_from_call("error", 0) == "failed"
    assert policy.result_from_call("error", 4) == "completed"  # they talked; the error came later


def test_decide():
    settings = CampaignSettings(retry=RetryPolicy(max_attempts=3, retry_after_minutes=30))
    now = ist(2026, 12, 7, 11, 0)
    assert policy.decide("completed", 1, settings, now) == policy.Decision("completed")
    assert policy.decide("cancelled", 1, settings, now) == policy.Decision("cancelled")
    retry = policy.decide("no_answer", 1, settings, now)
    assert retry.status == "queued" and retry.next_attempt_at == ist(2026, 12, 7, 11, 30)
    assert policy.decide("busy", 2, settings, now).status == "queued"
    assert policy.decide("busy", 3, settings, now) == policy.Decision("failed")  # out of attempts

    no_voicemail_retries = CampaignSettings(retry=RetryPolicy(retry_on=["no_answer", "busy"]))
    assert policy.decide("no_conversation", 1, no_voicemail_retries, now) == policy.Decision("failed")
    assert policy.decide("failed", 1, no_voicemail_retries, now) == policy.Decision("failed")


def test_provider_status_mapping():
    assert policy.PROVIDER_RESULTS == {"no-answer": "no_answer", "busy": "busy", "failed": "failed", "canceled": "failed"}
