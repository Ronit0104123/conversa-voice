"""
Built-in demo tool endpoints (public): the webhooks the templates and the demo
agent call, so tool calling works in a test call before a user has a backend.

They behave like a small booking system: deterministic slots, in-memory state
per process (a restart clears bookings), Asia/Kolkata time. Bad input never
raises; it returns {"error": "..."} with a short `message` the LLM can relay.

Request body: the runtime's webhook body {"tool", "arguments", "call"}; a bare
arguments object (e.g. from curl) is accepted too.
"""
from __future__ import annotations

import json
import re
import zlib
from datetime import date, datetime, time, timedelta
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

import structlog
from fastapi import APIRouter, Request

from app.agents.templates import demo_tools

logger = structlog.get_logger(__name__)

router = APIRouter(prefix="/api/demo-tools", tags=["demo-tools"])

TZ = ZoneInfo("Asia/Kolkata")
OPEN_HOUR, CLOSE_HOUR = 9, 18  # appointment slots: weekdays, on the hour, 9 AM–5 PM starts
SLOT_MINUTES = 30
SEARCH_DAYS = 14
_PARTS_OF_DAY = {"morning": (9, 12), "afternoon": (12, 17), "evening": (17, 18), "any": (OPEN_HOUR, CLOSE_HOUR)}
# Restaurant: lunch 12–15, dinner 18–23, last seating 22:00; tables per time slot.
_SEATINGS = ((time(12, 0), time(14, 30)), (time(18, 0), time(22, 0)))
_TABLES_PER_SLOT = 4
_MAX_PARTY = 12

# In-memory state (per process).
_bookings: Dict[str, Dict[str, Any]] = {}  # slot_id → booking
_reservations: Dict[str, List[Dict[str, Any]]] = {}  # "YYYY-MM-DDTHH:MM" → reservations


def reset_demo_state() -> None:
    """Forget every booking and reservation (tests)."""
    _bookings.clear()
    _reservations.clear()


def _now() -> datetime:
    return datetime.now(TZ)


# ── helpers ───────────────────────────────────────────────────────────────────

async def _arguments(request: Request) -> Dict[str, Any]:
    """The tool arguments from a webhook body or a bare JSON object; {} on garbage."""
    try:
        body = json.loads(await request.body() or b"{}")
    except (ValueError, UnicodeDecodeError):
        return {}
    if not isinstance(body, dict):
        return {}
    args = body.get("arguments", body)
    return args if isinstance(args, dict) else {}


def _str(args: Dict[str, Any], key: str) -> str:
    value = args.get(key)
    return str(value).strip() if value is not None else ""


def _error(code: str, message: str, **extra: Any) -> Dict[str, Any]:
    return {"error": code, "message": message, **extra}


def _hour_words(t: time) -> str:
    """10:00 → "10 AM", 14:30 → "2:30 PM", 12:00 → "12 PM"."""
    hour = t.hour % 12 or 12
    suffix = "AM" if t.hour < 12 else "PM"
    return f"{hour} {suffix}" if t.minute == 0 else f"{hour}:{t.minute:02d} {suffix}"


def _spoken(dt: datetime) -> str:
    return f"{dt.strftime('%A, %B')} {dt.day} at {_hour_words(dt.time())}"


def _spoken_day(d: date) -> str:
    return f"{d.strftime('%A, %B')} {d.day}"


def _parse_date(value: str) -> Optional[date]:
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


_TIME_RE = re.compile(r"^\s*(\d{1,2})(?:[:.](\d{2}))?\s*([ap])?\.?\s*m?\.?\s*$", re.IGNORECASE)


def _parse_time(value: str) -> Optional[time]:
    """'19:30', '7:30 PM', '7pm', '7.30 p.m.' → time; None if unparseable."""
    m = _TIME_RE.match(value or "")
    if not m:
        return None
    hour, minute, meridiem = int(m.group(1)), int(m.group(2) or 0), (m.group(3) or "").lower()
    if meridiem:
        if not 1 <= hour <= 12:
            return None
        hour = hour % 12 + (12 if meridiem == "p" else 0)
    if hour > 23 or minute > 59:
        return None
    return time(hour, minute)


def _code(prefix: str, *parts: str) -> str:
    """Deterministic 4-digit confirmation code for the given inputs."""
    return f"{prefix}-{zlib.crc32('|'.join(parts).lower().encode()) % 9000 + 1000}"


def _slot_id(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M")


def _slot_from_id(slot_id: str) -> Optional[datetime]:
    """A valid, bookable-in-principle slot start for `slot_id`, else None."""
    try:
        naive = datetime.strptime(slot_id.strip()[:16], "%Y-%m-%dT%H:%M")
    except ValueError:
        return None
    dt = naive.replace(tzinfo=TZ)
    if dt.weekday() >= 5 or dt.minute != 0 or not OPEN_HOUR <= dt.hour < CLOSE_HOUR:
        return None
    return dt


def _slot(dt: datetime) -> Dict[str, str]:
    return {"slot_id": _slot_id(dt), "starts_at": dt.isoformat(), "spoken": _spoken(dt)}


def _open_slots(day: date, part: str, earliest: datetime) -> List[datetime]:
    if day.weekday() >= 5:
        return []
    start, end = _PARTS_OF_DAY[part]
    out = []
    for hour in range(start, end):
        dt = datetime.combine(day, time(hour), tzinfo=TZ)
        if dt >= earliest and _slot_id(dt) not in _bookings:
            out.append(dt)
    return out


def _pick_two(slots: List[datetime]) -> List[datetime]:
    """The first open slot plus one at least two hours later when possible, so
    the caller hears two genuinely different options."""
    if len(slots) <= 2:
        return slots
    first = slots[0]
    later = next((s for s in slots[1:] if s - first >= timedelta(hours=2)), slots[1])
    return [first, later]


# ── endpoints ─────────────────────────────────────────────────────────────────

@router.get("")
async def list_demo_tools():
    """The WebhookTool definitions for every demo tool (URLs point at this server)."""
    return {"tools": [t.model_dump(mode="json") for t in demo_tools()]}


@router.post("/check_availability")
async def check_availability(request: Request):
    args = await _arguments(request)
    part = _str(args, "time_of_day").lower() or "any"
    if part not in _PARTS_OF_DAY:
        part = "any"
    now = _now()
    # Nothing sooner than the next full hour from now.
    earliest = (now + timedelta(hours=1)).replace(minute=0, second=0, microsecond=0)
    today = now.date()

    requested: Optional[date] = None
    raw_date = _str(args, "date")
    if raw_date:
        requested = _parse_date(raw_date)
        if requested is None:
            return _error("invalid_date", "Dates must look like 2026-10-14.")
        if requested < today:
            return _error("date_in_past", f"That date has passed. Today is {_spoken_day(today)}.")

    start = requested or today
    for offset in range(SEARCH_DAYS):
        day = start + timedelta(days=offset)
        slots = _open_slots(day, part, earliest)
        if slots:
            result: Dict[str, Any] = {"slots": [_slot(s) for s in _pick_two(slots)]}
            if requested and day != requested:
                result["note"] = (
                    f"Nothing open on {_spoken_day(requested)}"
                    + ("" if part == "any" else f" in the {part}")
                    + "; these are the next openings."
                )
            options = " or ".join(_spoken(s) for s in _pick_two(slots))
            prefix = f"{_spoken_day(requested)} is full, but " if requested and day != requested else ""
            many = len(result["slots"]) > 1
            result["say"] = f"{prefix}I have {options}. {'Which works better?' if many else 'Does that work?'}"
            return result
    return {"slots": [], "note": "No openings in the next two weeks."}


@router.post("/book_appointment")
async def book_appointment(request: Request):
    args = await _arguments(request)
    slot_id, name = _str(args, "slot_id"), _str(args, "name")
    if not slot_id:
        return _error("missing_slot_id", "Call check_availability first and pass one of its slot_id values.")
    if not name:
        return _error("missing_name", "Ask the caller for their name before booking.")
    dt = _slot_from_id(slot_id)
    if dt is None:
        return _error("invalid_slot", "That slot_id isn't valid. Use one returned by check_availability.")
    if dt < _now():
        return _error("slot_in_past", "That time has passed. Check availability again.")
    key = _slot_id(dt)
    if key in _bookings:  # no await between check and insert: atomic on the event loop
        return _error("slot_taken", "That slot was just taken. Check availability again for other times.")
    confirmation = _code("CNV", key, name)
    _bookings[key] = {
        "name": name,
        "phone": _str(args, "phone"),
        "purpose": _str(args, "purpose"),
        "confirmation": confirmation,
    }
    logger.info("demo_booking", slot=key, confirmation=confirmation)
    return {
        "booked": True,
        "confirmation": confirmation,
        "starts_at": dt.isoformat(),
        "minutes": SLOT_MINUTES,
        "spoken": f"{_spoken(dt)}, confirmation code {confirmation}",
        "say": f"You're booked for {_spoken(dt)}. Your confirmation code is {' '.join(confirmation.replace('-', ''))}. Anything else?",
    }


# Leads captured by the lead-qualification template (in memory, like the bookings).
_LEADS: list[dict] = []


@router.post("/save_lead")
async def save_lead(request: Request):
    args = await _arguments(request)
    name = _str(args, "name")
    if not name:
        return _error("missing_name", "Ask for the caller's name before saving the lead.")
    fields = {k: _str(args, k) for k in ("company", "need", "budget", "timeline", "email", "phone")}
    _LEADS.append({"name": name, **{k: v for k, v in fields.items() if v}})
    del _LEADS[:-500]  # bounded: it's a demo
    return {"saved": True}


@router.post("/reserve_table")
async def reserve_table(request: Request):
    args = await _arguments(request)
    name = _str(args, "name")
    day = _parse_date(_str(args, "date"))
    at = _parse_time(_str(args, "time"))
    try:
        party = int(float(_str(args, "party_size") or 0))
    except ValueError:
        party = 0
    if not name:
        return _error("missing_name", "Ask for a name for the reservation.")
    if day is None:
        return _error("invalid_date", "Dates must look like 2026-10-14.")
    if at is None:
        return _error("invalid_time", "Times must look like 19:30.")
    if party < 1:
        return _error("invalid_party_size", "Ask how many guests are coming.")
    if party > _MAX_PARTY:
        return _error("party_too_large", f"Parties over {_MAX_PARTY} are arranged with the manager.")
    when = datetime.combine(day, at, tzinfo=TZ)
    if when < _now():
        return _error("time_in_past", "That time has already passed.")
    if not any(open_ <= at <= last for open_, last in _SEATINGS):
        return _error("closed", "We seat lunch from 12 to 2:30 PM and dinner from 6 to 10 PM.")
    key = when.strftime("%Y-%m-%dT%H:%M")
    booked = _reservations.setdefault(key, [])
    if len(booked) >= _TABLES_PER_SLOT:
        return _error("fully_booked", "No tables left at that time. Offer half an hour earlier or later.")
    confirmation = _code("TBL", key, name, str(party))
    booked.append({"name": name, "party_size": party, "confirmation": confirmation})
    return {
        "reserved": True,
        "confirmation": confirmation,
        "starts_at": when.isoformat(),
        "party_size": party,
        "spoken": f"a table for {party} on {_spoken_day(day)} at {_hour_words(at)}, confirmation code {confirmation}",
        "say": f"Done, a table for {party} on {_spoken_day(day)} at {_hour_words(at)}. "
        f"Your confirmation code is {' '.join(confirmation.replace('-', ''))}. Anything else?",
    }
