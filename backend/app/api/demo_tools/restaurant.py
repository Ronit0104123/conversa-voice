"""Demo restaurant bookings: lunch 12–2:30 PM and dinner 6–10 PM seatings,
four tables per time slot, parties of up to 12."""
from __future__ import annotations

from datetime import datetime, time
from typing import Any, Dict, List

from fastapi import APIRouter, Request

from app.api.demo_tools import common

router = APIRouter()

SEATINGS = ((time(12, 0), time(14, 30)), (time(18, 0), time(22, 0)))
TABLES_PER_SLOT = 4
MAX_PARTY = 12

Book = Dict[str, List[Dict[str, Any]]]  # "YYYY-MM-DDTHH:MM" → reservations
reservations: common.PerCall[Book] = common.PerCall(dict)  # a book per call


def reset() -> None:
    reservations.clear()


def _party_size(args: Dict[str, Any]) -> int:
    try:
        size = float(common.text(args, "party_size") or 0)
        return int(size) if size.is_integer() else 0
    except ValueError:
        return 0


@router.post("/reserve_table")
async def reserve_table(request: Request):
    body = await common.read_body(request)
    args = common.arguments_of(body)
    name = common.text(args, "name")
    day = common.parse_date(common.text(args, "date"))
    at = common.parse_time(common.text(args, "time"))
    party = _party_size(args)
    if not name:
        return common.error("missing_name", "Ask for a name for the reservation.")
    if day is None:
        return common.error("invalid_date", "Dates must look like 2026-10-14.")
    if at is None:
        return common.error("invalid_time", "Times must look like 19:30.")
    if party < 1:
        return common.error("invalid_party_size", "Ask how many guests are coming.")
    if party > MAX_PARTY:
        return common.error("party_too_large", f"Parties over {MAX_PARTY} are arranged with the manager.")
    when = datetime.combine(day, at, tzinfo=common.TZ)
    if when < common.now():
        return common.error("time_in_past", "That time has already passed.")
    if not any(first <= at <= last for first, last in SEATINGS):
        return common.error("closed", "We seat lunch from 12 to 2:30 PM and dinner from 6 to 10 PM.")

    key = when.strftime("%Y-%m-%dT%H:%M")
    booked = reservations.of(common.call_id(body)).setdefault(key, [])
    if len(booked) >= TABLES_PER_SLOT:
        return common.error("fully_booked", "No tables left at that time. Offer half an hour earlier or later.")
    code = common.confirmation_code("TBL", key, name, str(party))
    booked.append({"name": name, "party_size": party, "confirmation": code})
    table = f"a table for {party} on {common.spoken_day(day)} at {common.hour_words(at)}"
    return {
        "reserved": True,
        "confirmation": code,
        "starts_at": when.isoformat(),
        "party_size": party,
        "spoken": f"{table}, confirmation code {common.say_code(code)}",  # no fixed "say": see appointments
    }
