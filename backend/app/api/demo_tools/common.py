"""Helpers shared by the demo tool endpoints: request parsing, errors and
saying dates and times the way a person would."""
from __future__ import annotations

import json
import re
import zlib
from datetime import date, datetime, time
from typing import Any, Dict, Optional
from zoneinfo import ZoneInfo

from fastapi import Request

TZ = ZoneInfo("Asia/Kolkata")


def now() -> datetime:
    return datetime.now(TZ)


async def read_body(request: Request) -> Dict[str, Any]:
    try:
        body = json.loads(await request.body() or b"{}")
    except (ValueError, UnicodeDecodeError):
        return {}
    return body if isinstance(body, dict) else {}


async def arguments(request: Request) -> Dict[str, Any]:
    """Tool arguments from the runtime's webhook body, or a bare JSON object
    (curl); {} for anything else."""
    body = await read_body(request)
    args = body.get("arguments", body)
    return args if isinstance(args, dict) else {}


def call_variables(body: Dict[str, Any]) -> Dict[str, str]:
    call = body.get("call")
    variables = call.get("variables") if isinstance(call, dict) else None
    return {str(k): str(v) for k, v in variables.items()} if isinstance(variables, dict) else {}


def text(args: Dict[str, Any], key: str) -> str:
    value = args.get(key)
    return str(value).strip() if value is not None else ""


def error(code: str, message: str, **extra: Any) -> Dict[str, Any]:
    return {"error": code, "message": message, **extra}


def hour_words(t: time) -> str:
    """10:00 → "10 AM", 14:30 → "2:30 PM", 12:00 → "12 PM"."""
    hour = t.hour % 12 or 12
    suffix = "AM" if t.hour < 12 else "PM"
    return f"{hour} {suffix}" if t.minute == 0 else f"{hour}:{t.minute:02d} {suffix}"


def spoken(dt: datetime) -> str:
    return f"{dt.strftime('%A, %B')} {dt.day} at {hour_words(dt.time())}"


def spoken_day(d: date) -> str:
    return f"{d.strftime('%A, %B')} {d.day}"


def parse_date(value: str) -> Optional[date]:
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


_TIME_RE = re.compile(r"^\s*(\d{1,2})(?:[:.](\d{2}))?\s*([ap])?\.?\s*m?\.?\s*$", re.IGNORECASE)


def parse_time(value: str) -> Optional[time]:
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


def confirmation_code(prefix: str, *parts: str) -> str:
    """Deterministic 4-digit code for the given inputs, e.g. CNV-4821."""
    return f"{prefix}-{zlib.crc32('|'.join(parts).lower().encode()) % 9000 + 1000}"


def say_code(code: str) -> str:
    """CNV-4821 → "C N V 4 8 2 1", so TTS reads it character by character."""
    return " ".join(code.replace("-", ""))
