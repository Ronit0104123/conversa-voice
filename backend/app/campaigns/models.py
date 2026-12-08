"""
Campaign settings and the status values campaigns and contacts move through.

A campaign is one agent calling a list of contacts. Each contact goes
queued → dialing → in_call → completed, or back to queued for a retry, or
to failed once its attempts run out.
"""
from __future__ import annotations

from datetime import time
from typing import List, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

CampaignStatus = Literal["draft", "running", "paused", "completed", "cancelled"]
ContactStatus = Literal["queued", "dialing", "in_call", "completed", "failed", "cancelled"]

# How one attempt to reach a contact ended.
#   completed        the agent had a conversation with them
#   no_conversation  the call connected but nobody spoke (voicemail, silence)
#   no_answer / busy / failed   the call never connected
#   cancelled        the campaign was cancelled while the call was being placed
AttemptResult = Literal["completed", "no_conversation", "no_answer", "busy", "failed", "cancelled"]
RETRYABLE: tuple[str, ...] = ("no_answer", "busy", "failed", "no_conversation")

ACTIVE_CONTACT_STATUSES = ("dialing", "in_call")
OPEN_CONTACT_STATUSES = ("queued", "dialing", "in_call")
EDITABLE_CAMPAIGN_STATUSES = ("draft", "paused")


class _Model(BaseModel):
    model_config = ConfigDict(extra="ignore")


class CallWindow(_Model):
    """When calls may be placed, in the contacts' local time. The default
    stays well inside India's 9 AM to 9 PM limit for commercial calls."""

    timezone: str = "Asia/Kolkata"
    # Weekdays, Monday = 0 … Sunday = 6.
    days: List[int] = Field(default_factory=lambda: [0, 1, 2, 3, 4, 5])
    start: time = time(10, 0)
    end: time = time(19, 0)

    @field_validator("timezone")
    @classmethod
    def _known_timezone(cls, v: str) -> str:
        try:
            ZoneInfo(v)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError(f"unknown timezone: {v}")
        return v

    @field_validator("days")
    @classmethod
    def _valid_days(cls, v: List[int]) -> List[int]:
        days = sorted(set(v))
        if not days or any(d < 0 or d > 6 for d in days):
            raise ValueError("days must be one or more of 0 (Monday) to 6 (Sunday)")
        return days

    @model_validator(mode="after")
    def _start_before_end(self) -> "CallWindow":
        if self.start >= self.end:
            raise ValueError("the call window must start before it ends")
        return self


class RetryPolicy(_Model):
    max_attempts: int = Field(default=3, ge=1, le=10)
    retry_after_minutes: int = Field(default=60, ge=5, le=7 * 24 * 60)
    retry_on: List[Literal["no_answer", "busy", "failed", "no_conversation"]] = Field(
        default_factory=lambda: list(RETRYABLE)
    )


class CampaignSettings(_Model):
    window: CallWindow = Field(default_factory=CallWindow)
    retry: RetryPolicy = Field(default_factory=RetryPolicy)
    max_concurrent_calls: int = Field(default=2, ge=1, le=50)
    # Carriers and Twilio throttle call starts; stay under it.
    calls_per_minute: int = Field(default=10, ge=1, le=120)
    # Caller ID. Empty uses TWILIO_FROM_NUMBER.
    from_number: str = ""
