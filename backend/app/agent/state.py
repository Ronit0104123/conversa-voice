"""Per-call state shared by every tool handler (passed as worker app_resources)."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Dict, List, Optional

if TYPE_CHECKING:
    from app.core.writer import CallWriter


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
    # Background, ordered DB writer for this call (None in unit tests → writes are awaited).
    writer: Optional["CallWriter"] = None

    async def write(self, fn, *args, **kwargs) -> None:
        """Queue a logging write, or run it inline when there's no writer."""
        if self.writer is not None:
            self.writer.submit(fn, *args, **kwargs)
        else:
            await fn(*args, **kwargs)

    @property
    def verified(self) -> bool:
        return self.patient_id is not None
