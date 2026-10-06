"""Per-call state shared by every tool handler (passed as worker app_resources)."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from app.core.call_record import CallRecord


@dataclass
class CallState:
    session_id: str
    channel: str = "web"  # web | phone
    caller_number: Optional[str] = None
    # Set once the caller passes identity verification (name + DOB).
    patient_id: Optional[str] = None
    patient_first_name: Optional[str] = None
    # Caller-message count when the chart lookup failed / identity was verified.
    not_found_at_turn: Optional[int] = None
    verified_at_turn: Optional[int] = None
    # Set when this call registered a new chart (makes registration idempotent).
    registered_patient_id: Optional[str] = None
    # Slots the agent has offered this call, so it can't book one it invented.
    offered_slots: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    actions: List[Dict[str, Any]] = field(default_factory=list)
    ending: bool = False
    # Chart matched to the caller's phone number at call start (a hint only:
    # nothing is revealed until verify_patient succeeds).
    phone_match_id: Optional[str] = None
    # The call report (stages, transcript, metrics); saved in the background.
    record: Optional[CallRecord] = None

    def __post_init__(self) -> None:
        if self.record is None:
            self.record = CallRecord(self.session_id, channel=self.channel, caller_number=self.caller_number)

    @property
    def verified(self) -> bool:
        return self.patient_id is not None
