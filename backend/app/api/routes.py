"""
Conversa Ai — REST API for the website and operator dashboard.

Mounted on the Pipecat runner's FastAPI app (see app/server.py) so one process
serves WebRTC signalling, phone media streams and this API.

PHI minimisation: list endpoints expose first name + last initial only. The
per-call transcript endpoint is the operator view — put it behind auth before
any real patient data flows through (see docs/HIPAA.md).
"""
from __future__ import annotations

import statistics
from collections import Counter
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import func, select

from app.clinic import scheduler
from app.config import get_app_config, get_clinic_config, stack_summary
from app.core.store import (
    Appointment,
    LeadRepo,
    MetricRepo,
    Session,
    SessionRepo,
    TranscriptRepo,
    get_session,
    init_db,
    to_dict,
)

router = APIRouter(prefix="/api")


@router.get("/health")
async def health():
    return {"status": "ok"}


@router.get("/config")
async def config():
    clinic = get_clinic_config()
    app_cfg = get_app_config()
    return {
        "stack": stack_summary(),
        "clinic": {
            "name": clinic.name,
            "agent_name": clinic.agent_name,
            "phone": clinic.phone,
            "hours": clinic.hours,
            "providers": [{"id": p.id, "name": p.name, "title": p.title} for p in clinic.providers],
        },
        "features": app_cfg.features,
        "caps": {"max_session_minutes": app_cfg.max_session_minutes},
        "demo_patients": [
            {"name": "Jordan Lee", "dob": "March 3, 1988", "try": "Book an annual physical"},
            {"name": "Marcus Johnson", "dob": "July 14, 1962", "try": "Reschedule a follow-up or refill metformin"},
            {"name": "Priya Shah", "dob": "November 21, 1975", "try": "Cancel an upcoming physical"},
        ],
    }


@router.get("/sessions")
async def list_sessions(limit: int = 50):
    await init_db()
    return {"sessions": [to_dict(s) for s in await SessionRepo.get_all(limit=min(limit, 200))]}


@router.get("/sessions/{session_id}")
async def get_call(session_id: str):
    await init_db()
    session = await SessionRepo.get(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")
    transcript = await TranscriptRepo.list_for_session(session_id)
    metrics = await MetricRepo.list_for_session(session_id)
    by_stage: dict[str, list[float]] = {}
    for m in metrics:
        if m.stage != "latency_breakdown":
            by_stage.setdefault(m.stage, []).append(m.value_ms)
    return {
        "session": to_dict(session),
        "transcript": [to_dict(t) for t in transcript],
        "latency": {k: round(statistics.median(v), 1) for k, v in by_stage.items()},
    }


@router.get("/appointments")
async def appointments(limit: int = 50):
    await init_db()
    clinic = get_clinic_config()
    rows = await scheduler.list_upcoming(limit=min(limit, 200))
    out = []
    for appt, patient in rows:
        provider = clinic.provider_by_id(appt.provider_id)
        vt = clinic.visit_types.get(appt.visit_type)
        out.append(
            {
                "id": appt.id,
                "patient": f"{patient.first_name} {patient.last_name[:1]}.",
                "provider": provider.name if provider else appt.provider_id,
                "visit_type": vt.label if vt else appt.visit_type,
                "starts_at": appt.starts_at.isoformat(timespec="minutes"),
                "status": appt.status,
                "source": appt.source,
                "session_id": appt.session_id,
            }
        )
    return {"appointments": out}


@router.get("/stats")
async def stats():
    await init_db()
    async with get_session() as db:
        sessions = list((await db.execute(select(Session))).scalars())
        agent_bookings = (
            await db.execute(
                select(func.count(Appointment.id)).where(Appointment.source == "voice_agent")
            )
        ).scalar() or 0

    finished = [s for s in sessions if s.ended_at]
    outcomes = Counter(s.outcome or "in_progress" for s in sessions)
    p50s = [s.latency_p50_ms for s in finished if s.latency_p50_ms]
    durations = [s.duration_secs for s in finished if s.duration_secs]
    resolved = sum(v for k, v in outcomes.items() if k in ("booked", "rescheduled", "cancelled", "refill", "info"))
    total = len(sessions)
    today = datetime.now(timezone.utc).date()
    return {
        "total_calls": total,
        "calls_today": sum(
            1 for s in sessions if (s.started_at.replace(tzinfo=timezone.utc) if not s.started_at.tzinfo else s.started_at).date() == today
        ),
        "outcomes": dict(outcomes),
        "automation_rate": round(resolved / total, 3) if total else None,
        "agent_bookings": agent_bookings,
        "median_latency_ms": round(statistics.median(p50s), 1) if p50s else None,
        "avg_duration_secs": round(statistics.mean(durations), 1) if durations else None,
        "leads": await LeadRepo.count(),
    }


class LeadIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    email: EmailStr
    organization: Optional[str] = Field(default=None, max_length=200)
    role: Optional[str] = Field(default=None, max_length=120)
    call_volume: Optional[str] = Field(default=None, max_length=60)
    message: Optional[str] = Field(default=None, max_length=2000)


@router.post("/leads", status_code=201)
async def create_lead(lead: LeadIn):
    await init_db()
    row = await LeadRepo.create(**lead.model_dump())
    return {"id": row.id, "ok": True}
