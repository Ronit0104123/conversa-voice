"""
Conversa Ai — scheduling engine.

Stands in for an EHR / practice-management integration (Epic, athenahealth,
eClinicalWorks … via FHIR R4 `Slot` / `Appointment`). The agent's tools only
talk to the functions in this module, so swapping in a real integration means
re-implementing this file and nothing else.

All datetimes here are naive *clinic-local* times (clinic.yaml timezone).
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import List, Optional
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.config import get_clinic_config
from app.core.store import Appointment, Patient, _utcnow, get_session

class SlotTaken(Exception):
    """Another caller booked this provider + start time first (unique index)."""


WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
SLOT_MINUTES = 20

# Bookable blocks per weekday (start, end). Lunch is blocked 12:00–13:00.
_BLOCKS = {
    "saturday": [(time(9, 0), time(13, 0))],
    "default": [(time(8, 0), time(12, 0)), (time(13, 0), time(17, 0))],
}


def now_local() -> datetime:
    """Current clinic-local time (naive)."""
    tz = ZoneInfo(get_clinic_config().timezone)
    return datetime.now(tz).replace(tzinfo=None, second=0, microsecond=0)


def spoken_datetime(dt: datetime) -> str:
    """'Tuesday, October 14 at 9:40 AM' / '… at 10 AM' — formatted for speech."""
    hour = dt.strftime("%I").lstrip("0")
    clock = f"{hour} {dt.strftime('%p')}" if dt.minute == 0 else f"{hour}:{dt.strftime('%M %p')}"
    return f"{dt.strftime('%A, %B')} {dt.day} at {clock}"


@dataclass
class Slot:
    provider_id: str
    provider_name: str
    starts_at: datetime

    def to_dict(self) -> dict:
        return {
            "slot_id": f"{self.provider_id}|{self.starts_at.isoformat(timespec='minutes')}",
            "provider_id": self.provider_id,
            "provider": self.provider_name,
            "starts_at": self.starts_at.isoformat(timespec="minutes"),
            "spoken": spoken_datetime(self.starts_at),
        }


def parse_slot_id(slot_id: str) -> tuple[str, datetime]:
    provider_id, iso = slot_id.split("|", 1)
    return provider_id, datetime.fromisoformat(iso)


def _looks_prebooked(provider_id: str, starts_at: datetime) -> bool:
    """Deterministically mark ~55% of slots as taken so the calendar feels real."""
    digest = hashlib.sha1(f"{provider_id}{starts_at.isoformat()}".encode()).digest()
    return digest[0] % 100 < 55


def _day_slots(day: date) -> List[datetime]:
    weekday = WEEKDAYS[day.weekday()]
    if weekday == "sunday":
        return []
    out = []
    for start, end in _BLOCKS.get(weekday, _BLOCKS["default"]):
        cursor = datetime.combine(day, start)
        while cursor + timedelta(minutes=SLOT_MINUTES) <= datetime.combine(day, end):
            out.append(cursor)
            cursor += timedelta(minutes=SLOT_MINUTES)
    return out


async def _booked_starts(provider_id: str, start: datetime, end: datetime) -> set[datetime]:
    return (await _booked_by_provider([provider_id], start, end))[provider_id]


async def _booked_by_provider(provider_ids: list[str], start: datetime, end: datetime) -> dict[str, set[datetime]]:
    """Booked start times per provider in one query (one DB round trip)."""
    out: dict[str, set[datetime]] = {pid: set() for pid in provider_ids}
    async with get_session() as db:
        rows = await db.execute(
            select(Appointment.provider_id, Appointment.starts_at).where(
                Appointment.provider_id.in_(provider_ids),
                Appointment.status == "booked",
                Appointment.starts_at >= start,
                Appointment.starts_at < end,
            )
        )
        for pid, starts_at in rows.all():
            out[pid].add(starts_at)
    return out


async def find_slots(
    *,
    visit_type: str,
    provider_id: Optional[str] = None,
    earliest: Optional[date] = None,
    latest: Optional[date] = None,
    time_of_day: str = "any",
    limit: int = 3,
) -> List[Slot]:
    """Open slots, spread across days so the caller hears real choices."""
    clinic = get_clinic_config()
    now = now_local()
    earliest = max(earliest or now.date(), now.date())
    latest = latest or earliest + timedelta(days=14)
    if latest < earliest:
        latest = earliest + timedelta(days=7)

    providers = [p for p in clinic.providers if provider_id in (None, p.id)]
    # Sick / urgent / vaccine visits go to whoever is in; physicals prefer MDs.
    if provider_id is None and visit_type in ("annual_physical", "new_patient"):
        providers = [p for p in providers if "annual physical" in p.specialties] or providers

    window_start = datetime.combine(earliest, time.min)
    window_end = datetime.combine(latest + timedelta(days=1), time.min)
    booked = await _booked_by_provider([p.id for p in providers], window_start, window_end)

    slots: List[Slot] = []
    used_days: set[date] = set()
    day = earliest
    while day <= latest and len(slots) < limit:
        weekday = WEEKDAYS[day.weekday()]
        for starts_at in _day_slots(day):
            if starts_at <= now + timedelta(minutes=30):
                continue
            if time_of_day == "morning" and starts_at.hour >= 12:
                continue
            if time_of_day == "afternoon" and starts_at.hour < 12:
                continue
            for p in providers:
                if weekday not in p.days:
                    continue
                if starts_at in booked[p.id] or _looks_prebooked(p.id, starts_at):
                    continue
                slots.append(Slot(p.id, p.name, starts_at))
                used_days.add(day)
                break
            if day in used_days:
                break  # one option per day reads better on the phone
        day += timedelta(days=1)
    return slots[:limit]


async def is_slot_open(provider_id: str, starts_at: datetime) -> bool:
    if starts_at <= now_local():
        return False
    if starts_at not in _day_slots(starts_at.date()):
        return False
    clinic = get_clinic_config()
    provider = clinic.provider_by_id(provider_id)
    if not provider or WEEKDAYS[starts_at.weekday()] not in provider.days:
        return False
    if _looks_prebooked(provider_id, starts_at):
        return False
    booked = await _booked_starts(provider_id, starts_at, starts_at + timedelta(minutes=1))
    return not booked


# ── Patients ──────────────────────────────────────────────────────────────────

async def find_patient(last_name: str, dob: date, first_name: Optional[str] = None) -> Optional[Patient]:
    async with get_session() as db:
        q = select(Patient).where(
            func.lower(Patient.last_name) == last_name.strip().lower(),
            Patient.dob == dob,
        )
        matches = list((await db.execute(q)).scalars())
    if first_name and len(matches) > 1:
        fn = first_name.strip().lower()
        matches = [m for m in matches if m.first_name.lower().startswith(fn[:3])] or matches
    return matches[0] if matches else None


def normalize_phone(raw: Optional[str]) -> Optional[str]:
    """Last 10 digits ("+1 (408) 555-0142" and "4085550142" compare equal)."""
    digits = re.sub(r"\D", "", raw or "")
    return digits[-10:] if len(digits) >= 10 else None


async def find_patients_by_phone(phone: Optional[str]) -> List[Patient]:
    """Charts whose phone matches the caller ID (a family can share one number)."""
    want = normalize_phone(phone)
    if not want:
        return []
    async with get_session() as db:
        rows = await db.execute(select(Patient).where(Patient.phone.like(f"%{want[-4:]}")))
        return [p for p in rows.scalars() if normalize_phone(p.phone) == want]


async def create_patient(
    first_name: str, last_name: str, dob: date, phone: Optional[str], insurance: Optional[str]
) -> Patient:
    async with get_session() as db:
        p = Patient(
            first_name=first_name.strip().title(),
            last_name=last_name.strip().title(),
            dob=dob,
            phone=phone,
            insurance=insurance,
            medications=[],
        )
        db.add(p)
        await db.commit()
        return p


async def get_patient(patient_id: str) -> Optional[Patient]:
    async with get_session() as db:
        return await db.get(Patient, patient_id)


# ── Appointments ──────────────────────────────────────────────────────────────

async def upcoming_for_patient(patient_id: str) -> List[Appointment]:
    async with get_session() as db:
        rows = await db.execute(
            select(Appointment)
            .where(
                Appointment.patient_id == patient_id,
                Appointment.status == "booked",
                Appointment.starts_at >= now_local(),
            )
            .order_by(Appointment.starts_at)
        )
        return list(rows.scalars())


async def book(
    *,
    patient_id: str,
    provider_id: str,
    starts_at: datetime,
    visit_type: str,
    reason: Optional[str],
    session_id: Optional[str],
    source: str = "voice_agent",
) -> Appointment:
    clinic = get_clinic_config()
    minutes = clinic.visit_types[visit_type].minutes if visit_type in clinic.visit_types else SLOT_MINUTES
    async with get_session() as db:
        appt = Appointment(
            patient_id=patient_id,
            provider_id=provider_id,
            starts_at=starts_at,
            visit_type=visit_type,
            reason=reason,
            minutes=minutes,
            source=source,
            session_id=session_id,
        )
        db.add(appt)
        try:
            await db.commit()
        except IntegrityError as e:
            raise SlotTaken(f"{provider_id} {starts_at}") from e
        return appt


async def cancel(appointment_id: str) -> Optional[Appointment]:
    async with get_session() as db:
        appt = await db.get(Appointment, appointment_id)
        if not appt or appt.status != "booked":
            return None
        appt.status = "cancelled"
        appt.updated_at = _utcnow()
        await db.commit()
        return appt


async def move(appointment_id: str, provider_id: str, starts_at: datetime) -> Optional[Appointment]:
    async with get_session() as db:
        appt = await db.get(Appointment, appointment_id)
        if not appt or appt.status != "booked":
            return None
        appt.provider_id = provider_id
        appt.starts_at = starts_at
        appt.updated_at = _utcnow()
        try:
            await db.commit()
        except IntegrityError as e:
            raise SlotTaken(f"{provider_id} {starts_at}") from e
        return appt


async def list_upcoming(limit: int = 50) -> List[tuple[Appointment, Patient]]:
    async with get_session() as db:
        rows = await db.execute(
            select(Appointment, Patient)
            .join(Patient, Patient.id == Appointment.patient_id)
            .where(Appointment.starts_at >= now_local() - timedelta(hours=12))
            .order_by(Appointment.starts_at)
            .limit(limit)
        )
        return [(a, p) for a, p in rows.all()]
