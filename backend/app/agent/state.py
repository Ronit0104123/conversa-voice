"""Per-call state shared by every tool handler (passed as worker app_resources)."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Dict, List, Optional

from app.agent.booking import BookingGuard
from app.core.call_record import CallRecord


@dataclass
class OrderUpdates:
    """Serialize decisions about the single order assigned to this call."""
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    last_action: str = ""
    delivery_date: str = ""
    today: date | None = None


@dataclass
class CallState:
    session_id: str
    channel: str = "web"  # web | phone
    caller_number: Optional[str] = None
    agent_id: Optional[str] = None
    agent_version: Optional[int] = None
    # The call's resolved {{variables}} (agent defaults + per-call overrides);
    # sent to webhook tools and the post-call webhook.
    variables: Dict[str, str] = field(default_factory=dict)
    # Sanitized action cards shown in the browser (no raw tool arguments/results).
    actions: List[Dict[str, Any]] = field(default_factory=list)
    # Set once the call is wrapping up (goodbye queued), so nothing else starts.
    ending: bool = False
    # The call report (stages, transcript, metrics); saved in the background.
    record: Optional[CallRecord] = None

    booking: BookingGuard = field(default_factory=BookingGuard)
    order: OrderUpdates = field(default_factory=OrderUpdates)

    def __post_init__(self) -> None:
        if self.record is None:
            self.record = CallRecord(
                self.session_id,
                channel=self.channel,
                caller_number=self.caller_number,
                agent_id=self.agent_id,
                agent_version=self.agent_version,
            )
