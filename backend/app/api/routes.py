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

import hmac
import os

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import func, select

from app.clinic import scheduler
from app.config import get_app_config, get_clinic_config, stack_summary
from app.core.mailer import notify_new_lead
from app.core.store import Appointment, Call, CallRepo, LeadRepo, get_session, init_db

router = APIRouter(prefix="/api")


def require_admin(request: Request) -> None:
    """Calls, transcripts and bookings are private (patient data).

    Send `Authorization: Bearer <ADMIN_TOKEN>`. If ADMIN_TOKEN isn't set, only
    requests from this machine are allowed (local development).
    """
    token = os.getenv("ADMIN_TOKEN", "")
    if not token:
        if request.client and request.client.host in ("127.0.0.1", "::1", "localhost"):
            return
        raise HTTPException(status_code=401, detail="Admin access required")
    sent = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
    if not hmac.compare_digest(sent, token):
        raise HTTPException(status_code=401, detail="Admin access required")


admin = [Depends(require_admin)]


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


def _call_summary(c: Call) -> dict:
    """List view of a call (shape kept compatible with the dashboard)."""
    stack = c.stack or {}
    return {
        "id": c.id,
        "started_at": c.started_at.isoformat() if c.started_at else None,
        "ended_at": c.ended_at.isoformat() if c.ended_at else None,
        "channel": c.channel,
        "outcome": c.outcome,
        "stages": [s["code"] for s in (c.stages or [])],
        "duration_secs": c.duration_secs,
        "turn_count": c.turn_count,
        "latency_p50_ms": (c.metrics or {}).get("p50_ms"),
        "latency_p95_ms": (c.metrics or {}).get("p95_ms"),
        "estimated_cost_usd": (c.usage or {}).get("cost_usd"),
        "llm_provider": stack.get("llm"),
        "llm_model": stack.get("llm_model"),
        "provider_mode": stack.get("mode"),
    }


@router.get("/sessions", dependencies=admin)
async def list_sessions(limit: int = 50):
    await init_db()
    return {"sessions": [_call_summary(c) for c in await CallRepo.recent(limit=min(limit, 200))]}


@router.get("/sessions/{session_id}", dependencies=admin)
async def get_call(session_id: str):
    """The full call report: stage codes, transcript, latency, usage."""
    await init_db()
    call = await CallRepo.get(session_id)
    if not call:
        raise HTTPException(status_code=404, detail="Session not found")
    metrics = call.metrics or {}
    latency = dict(metrics.get("stages") or {})
    if metrics.get("p50_ms") is not None:
        latency["user_to_bot"] = metrics["p50_ms"]
    return {
        "session": _call_summary(call),
        "stages": call.stages or [],
        "transcript": [
            {
                "id": i,
                "role": line.get("role"),
                "text": line.get("text"),
                "data": line.get("data"),
                "interrupted": bool(line.get("interrupted")),
                "created_at": line.get("at"),
            }
            for i, line in enumerate(call.transcript or [])
        ],
        "latency": latency,
        "usage": call.usage or {},
    }


@router.get("/appointments", dependencies=admin)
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


@router.get("/stats", dependencies=admin)
async def stats():
    await init_db()
    calls = await CallRepo.all_for_stats()
    async with get_session() as db:
        agent_bookings = (
            await db.execute(
                select(func.count(Appointment.id)).where(Appointment.source == "voice_agent")
            )
        ).scalar() or 0

    finished = [c for c in calls if c.ended_at]
    outcomes = Counter(c.outcome or "in_progress" for c in calls)
    p50s = [c.p50 for c in finished if c.p50]
    durations = [c.duration_secs for c in finished if c.duration_secs]
    resolved = sum(v for k, v in outcomes.items() if k in ("booked", "rescheduled", "cancelled", "refill", "info"))
    total = len(calls)
    today = datetime.now(timezone.utc).date()
    return {
        "total_calls": total,
        "calls_today": sum(
            1 for c in calls if (c.started_at.replace(tzinfo=timezone.utc) if not c.started_at.tzinfo else c.started_at).date() == today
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
async def create_lead(lead: LeadIn, background: BackgroundTasks):
    await init_db()
    row = await LeadRepo.create(**lead.model_dump())
    # Email after responding, so the form never waits on SMTP.
    background.add_task(notify_new_lead, lead.model_dump())
    return {"id": row.id, "ok": True}
