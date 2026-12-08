"""Per-call state shared by every tool handler (passed as worker app_resources)."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from app.core.call_record import CallRecord
from app.core.store import Doc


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
    # Outbound campaign calls: the contact being called.
    campaign_id: Optional[str] = None
    contact: Optional[Doc] = None

    def __post_init__(self) -> None:
        if self.record is None:
            self.record = CallRecord(
                self.session_id,
                channel=self.channel,
                caller_number=self.caller_number,
                agent_id=self.agent_id,
                agent_version=self.agent_version,
            )
        self.record.campaign_id = self.campaign_id
        self.record.contact_id = self.contact.id if self.contact else None
