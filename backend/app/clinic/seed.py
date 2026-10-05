"""Seed the demo practice with a few patients and existing appointments."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta

from sqlalchemy import func, select

from app.core.store import Appointment, Patient, get_session

# Fictional demo patients — callers can say these names to try the
# reschedule / cancel / refill flows.
DEMO_PATIENTS = [
    dict(first_name="Jordan", last_name="Lee", dob=date(1988, 3, 3), phone="(415) 555-0181",
         insurance="Aetna", primary_provider_id="dr-patel", medications=["lisinopril 10 mg"]),
    dict(first_name="Marcus", last_name="Johnson", dob=date(1962, 7, 14), phone="(650) 555-0117",
         insurance="Medicare", primary_provider_id="dr-okafor",
         medications=["metformin 500 mg", "atorvastatin 20 mg"]),
    dict(first_name="Priya", last_name="Shah", dob=date(1975, 11, 21), phone="(408) 555-0199",
         insurance="Blue Shield of California", primary_provider_id="dr-patel",
         medications=["levothyroxine 50 mcg"]),
    dict(first_name="Emily", last_name="Chen", dob=date(1994, 1, 30), phone="(415) 555-0123",
         insurance="Cigna", primary_provider_id="np-reyes", medications=[]),
]


def _next_weekday(start: date, weekday: int) -> date:
    days = (weekday - start.weekday()) % 7 or 7
    return start + timedelta(days=days)


async def seed_demo_data() -> None:
    async with get_session() as db:
        count = (await db.execute(select(func.count(Patient.id)))).scalar() or 0
        if count:
            return

        patients = [Patient(**p) for p in DEMO_PATIENTS]
        db.add_all(patients)
        await db.flush()
        by_name = {p.first_name: p for p in patients}

        today = date.today()
        db.add_all(
            [
                Appointment(
                    patient_id=by_name["Marcus"].id,
                    provider_id="dr-okafor",
                    visit_type="follow_up",
                    reason="Diabetes follow-up",
                    starts_at=datetime.combine(_next_weekday(today, 3), time(10, 20)),
                    minutes=20,
                ),
                Appointment(
                    patient_id=by_name["Priya"].id,
                    provider_id="dr-patel",
                    visit_type="annual_physical",
                    reason="Annual physical",
                    starts_at=datetime.combine(_next_weekday(today, 1), time(14, 0)),
                    minutes=40,
                ),
            ]
        )
        await db.commit()
