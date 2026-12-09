"""
Quality endpoints for the Studio: an agent's flag rates and turn-taking
waits across its recent calls, and re-running the flags on a stored call
(after the rules change, or for calls made before flags existed).
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from app.api.auth import require_admin, require_viewer
from app.core.store import CallRepo, init_db
from app.quality.flags import flag_call, summarize
from app.quality.report import quality_report

router = APIRouter(prefix="/api", tags=["quality"])


async def _db_ready() -> None:
    await init_db()


@router.get("/agents/{agent_id}/quality", dependencies=[Depends(require_viewer), Depends(_db_ready)])
async def agent_quality(agent_id: str, limit: int = 200):
    """Flag rates per caller turn and turn-taking waits, overall and per version."""
    return quality_report(await CallRepo.quality_rows(agent_id, max(1, min(limit, 1000))))


@router.post("/calls/{call_id}/flags", dependencies=[Depends(require_admin), Depends(_db_ready)])
async def reflag_call(call_id: str):
    call = await CallRepo.get(call_id)
    if call is None:
        raise HTTPException(status_code=404, detail="Call not found")
    flags = flag_call(call.turn_log or {})
    quality = summarize(call.turn_log or {}, flags)
    await CallRepo.save(call_id, flags=flags, quality=quality)
    return {"flags": flags, "quality": quality}
