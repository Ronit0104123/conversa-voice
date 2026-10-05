"""Per-call state shared by every tool handler (passed as worker app_resources)."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class CallState:
    session_id: str
    channel: str = "web"  # web | phone
    caller_number: Optional[str] = None
    # Set once the caller passes identity verification (name + DOB).
    patient_id: Optional[str] = None
    patient_first_name: Optional[str] = None
    # Slots the agent has offered this call, so it can't book one it invented.
    offered_slots: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    actions: List[Dict[str, Any]] = field(default_factory=list)
    ending: bool = False

    @property
    def verified(self) -> bool:
        return self.patient_id is not None
