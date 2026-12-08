"""The interface campaigns use to place calls, independent of the carrier."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Protocol


class TelephonyError(Exception):
    """The provider refused or couldn't be reached. `retryable` is False for
    errors another attempt won't fix (invalid number, unverified caller ID)."""

    def __init__(self, message: str, retryable: bool = True) -> None:
        super().__init__(message)
        self.retryable = retryable


@dataclass
class OutboundCall:
    to: str
    from_number: str
    # Handed to the bot when the media stream connects (Twilio <Parameter>s).
    stream_parameters: Dict[str, str] = field(default_factory=dict)
    # Where the provider reports ringing / no-answer / busy / completed.
    status_callback_url: str = ""
    ring_timeout_secs: int = 30


class TelephonyProvider(Protocol):
    name: str

    async def place_call(self, call: OutboundCall) -> str:
        """Start the call; returns the provider's call id."""
        ...
