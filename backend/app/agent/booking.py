"""Per-call guard shared by live and simulated appointment tools."""
import re
from dataclasses import dataclass

_EXISTING = re.compile(
    r"\b(?:my (?:existing|current|upcoming)|existing|already (?:have|had|booked)(?: an?)?) (?:appointment|booking)\b|"
    r"\b(?:check|move|change|cancel|reschedule) (?:my |the )?(?:appointment|booking)\b|"
    r"(?:^|[.,!?]\s*|\b(?:hi|hello) )(?:i have|i['’]ve got) an appointment\b|"
    r"\b(?:move|reschedule|cancel) (?:my )?(?:[a-z]+['’]s |tomorrow |today )appointment\b|"
    r"(?:मेरा|मेरी|mera|meri).{0,40}(?:appointment|अपॉइंटमेंट|booking) (?:है|थी|था|hai)|"
    r"(?:पुराना|पुरानी|purana|purani) (?:वाला|वाली|wala|wali|appointment|booking)|"
    r"(?:पहले से|पहले ही|already) (?:मेरी |मेरा |meri |mera )?(?:appointment|अपॉइंटमेंट|बुकिंग|booked|book है)|"
    r"(?:appointment|अपॉइंटमेंट|बुकिंग).{0,25}(?:पहले से|पहले ही|already)", re.I,
)


_NO_BOOKING = re.compile(
    r"\b(?:no|without an?|(?:don['’]t|do not) (?:already )?have an?) (?:existing )?(?:appointment|booking)\b|"
    r"(?:पहले से|पहले ही).{0,15}(?:appointment|अपॉइंटमेंट|बुकिंग) नहीं", re.I,
)


def existing_appointment(messages: list) -> bool:
    # ASR can split "I already have" and "an appointment" at a pause.
    # Never concatenate across a question asked by the agent.
    fragment = ""
    for message in messages:
        if message.get("role") != "user":
            fragment = ""
            continue
        fragment = f"{fragment} {message.get('content', '')}".strip()
        if _EXISTING.search(_NO_BOOKING.sub("", fragment)):
            return True
    return False


@dataclass
class BookingGuard:
    locked: bool = False

    def begin(self, messages: list) -> dict | None:
        if self.locked:
            return {"error": "duplicate_booking", "instruction": "Do not book again. Check the previous booking result."}
        if existing_appointment(messages):
            return {"error": "existing_appointment", "instruction": "Do not create a booking. Refer the caller to reception to verify the existing appointment."}
        self.locked = True
        return None
