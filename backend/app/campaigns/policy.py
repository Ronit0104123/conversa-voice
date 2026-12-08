"""What happens to a contact after each call attempt."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Optional

from app.campaigns import schedule
from app.campaigns.models import AttemptResult, CampaignSettings, ContactStatus

# Twilio's final call statuses → our attempt results. "completed" isn't
# here: a connected call is settled by the bot when the conversation ends.
PROVIDER_RESULTS = {"no-answer": "no_answer", "busy": "busy", "failed": "failed", "canceled": "failed"}


@dataclass(frozen=True)
class Decision:
    status: ContactStatus
    next_attempt_at: Optional[datetime] = None


def result_from_call(outcome: Optional[str], caller_turns: int) -> AttemptResult:
    """The attempt result for a call that connected to the agent."""
    if outcome == "error" and caller_turns == 0:
        return "failed"
    if caller_turns == 0:
        return "no_conversation"
    return "completed"


def decide(result: AttemptResult, attempts: int, settings: CampaignSettings, now: datetime) -> Decision:
    """`attempts` counts the attempt that just ended."""
    if result == "completed":
        return Decision("completed")
    if result == "cancelled":
        return Decision("cancelled")
    if result in settings.retry.retry_on and attempts < settings.retry.max_attempts:
        return Decision("queued", schedule.retry_at(settings.window, settings.retry, now))
    return Decision("failed")
