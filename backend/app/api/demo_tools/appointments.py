"""Demo appointment calendar: weekdays, hourly slots from 9 AM to 5 PM.
Each call has a calendar of its own (common.PerCall)."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
from typing import Any, Dict, List, Optional

import structlog
from fastapi import APIRouter, Request

from app.api.demo_tools import common

logger = structlog.get_logger(__name__)
router = APIRouter()

OPEN_HOUR, CLOSE_HOUR = 9, 18
SLOT_MINUTES = 30
SEARCH_DAYS = 14
PARTS_OF_DAY = {"morning": (9, 12), "afternoon": (12, 17), "evening": (17, 18), "any": (OPEN_HOUR, CLOSE_HOUR)}

Calendar = Dict[str, Dict[str, Any]]  # slot_id → booking
bookings: common.PerCall[Calendar] = common.PerCall(dict)


def reset() -> None:
    bookings.clear()


def slot_id(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M")


def slot_from_id(value: str) -> Optional[datetime]:
    """The slot start for `value` if it's a bookable hour in principle."""
    try:
        naive = datetime.strptime(value.strip()[:16], "%Y-%m-%dT%H:%M")
    except ValueError:
        return None
    dt = naive.replace(tzinfo=common.TZ)
    if dt.weekday() >= 5 or dt.minute != 0 or not OPEN_HOUR <= dt.hour < CLOSE_HOUR:
        return None
    return dt


def _slot(dt: datetime) -> Dict[str, str]:
    return {"slot_id": slot_id(dt), "starts_at": dt.isoformat(), "spoken": common.spoken(dt)}


def _open_slots(calendar: Calendar, day: date, part: str, earliest: datetime) -> List[datetime]:
    if day.weekday() >= 5:
        return []
    start, end = PARTS_OF_DAY[part]
    slots = (datetime.combine(day, time(hour), tzinfo=common.TZ) for hour in range(start, end))
    return [dt for dt in slots if dt >= earliest and slot_id(dt) not in calendar]


def _pick_two(slots: List[datetime]) -> List[datetime]:
    """The first open slot plus one at least two hours later when possible,
    so the caller hears two genuinely different options."""
    if len(slots) <= 2:
        return slots
    first = slots[0]
    later = next((s for s in slots[1:] if s - first >= timedelta(hours=2)), slots[1])
    return [first, later]


@router.post("/check_availability")
async def check_availability(request: Request):
    body = await common.read_body(request)
    args, calendar = common.arguments_of(body), bookings.of(common.call_id(body))
    part = common.text(args, "time_of_day").lower() or "any"
    if part not in PARTS_OF_DAY:
        part = "any"
    now = common.now()
    earliest = (now + timedelta(hours=1)).replace(minute=0, second=0, microsecond=0)
    today = now.date()

    requested: Optional[date] = None
    raw_date = common.text(args, "date")
    if raw_date:
        requested = common.parse_date(raw_date)
        if requested is None:
            return common.error("invalid_date", "Dates must look like 2026-10-14.")
        if requested < today:
            return common.error("date_in_past", f"That date has passed. Today is {common.spoken_day(today)}.")

    start = requested or today
    for offset in range(SEARCH_DAYS):
        day = start + timedelta(days=offset)
        slots = _pick_two(_open_slots(calendar, day, part, earliest))
        if not slots:
            continue
        moved = requested is not None and day != requested
        result: Dict[str, Any] = {"slots": [_slot(s) for s in slots]}
        if moved:
            result["note"] = (
                f"Nothing open on {common.spoken_day(requested)}"
                + ("" if part == "any" else f" in the {part}")
                + "; these are the next openings."
            )
        options = " or ".join(common.spoken(s) for s in slots)
        prefix = f"{common.spoken_day(requested)} is full, but " if moved else ""
        result["say"] = f"{prefix}I have {options}. {'Which works better?' if len(slots) > 1 else 'Does that work?'}"
        return result
    return {"slots": [], "note": "No openings in the next two weeks."}


@router.post("/book_appointment")
async def book_appointment(request: Request):
    body = await common.read_body(request)
    args, calendar = common.arguments_of(body), bookings.of(common.call_id(body))
    requested_slot, name = common.text(args, "slot_id"), common.text(args, "name")
    if not requested_slot:
        return common.error("missing_slot_id", "Call check_availability first and pass one of its slot_id values.")
    if not name:
        return common.error("missing_name", "Ask the caller for their name before booking.")
    dt = slot_from_id(requested_slot)
    if dt is None:
        return common.error("invalid_slot", "That slot_id isn't valid. Use one returned by check_availability.")
    if dt < common.now():
        return common.error("slot_in_past", "That time has passed. Check availability again.")
    key = slot_id(dt)
    # No await between the check and the insert, so this is atomic on the event loop.
    if key in calendar:
        return common.error("slot_taken", "That slot was just taken. Check availability again for other times.")
    code = common.confirmation_code("CNV", key, name)
    calendar[key] = {
        "name": name,
        "phone": common.text(args, "phone"),
        "purpose": common.text(args, "purpose"),
        "confirmation": code,
    }
    logger.info("demo_booking", slot=key, confirmation=code)
    return {
        "booked": True,
        "confirmation": code,
        "starts_at": dt.isoformat(),
        "minutes": SLOT_MINUTES,
        "spoken": f"{common.spoken(dt)}, confirmation code {code}",
        "say": f"You're booked for {common.spoken(dt)}. Your confirmation code is {common.say_code(code)}. Anything else?",
    }
