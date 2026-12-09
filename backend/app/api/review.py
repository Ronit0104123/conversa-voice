"""
The review queue: flagged turns waiting for a person to listen and answer.

Admin only, even in a public Studio: it plays callers' voices and shows
what they said.
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.api.auth import require_admin
from app.core.store import CallRepo, init_db
from app.quality.labels import REVIEWABLE, LabelError, make_label, pending, remove, tally, upsert

router = APIRouter(prefix="/api", tags=["review"])

# Calls scanned for open flags per request; a queue page only needs the newest.
SCAN_CALLS = 300


async def _db_ready() -> None:
    await init_db()


_admin = [Depends(require_admin), Depends(_db_ready)]


class LabelIn(BaseModel):
    turn: int = Field(ge=0)
    flag: str
    answer: str
    transcript: Optional[str] = None


@router.get("/review", dependencies=_admin)
async def review_queue(agent_id: Optional[str] = None, limit: int = Query(30, ge=1, le=200)):
    """Unanswered flags, newest call first, plus how many answers there are so far."""
    calls = await CallRepo.recorded_rows(agent_id, limit=SCAN_CALLS, flag_types=sorted(REVIEWABLE))
    items = [item for call in calls for item in pending(call)]
    return {"items": items[:limit], "pending": len(items), "answers": tally(calls)}


async def _call_or_404(call_id: str):
    call = await CallRepo.get(call_id)
    if call is None:
        raise HTTPException(status_code=404, detail="Call not found")
    return call


@router.put("/calls/{call_id}/labels", dependencies=_admin)
async def save_label(call_id: str, body: LabelIn):
    call = await _call_or_404(call_id)
    try:
        label = make_label(call, body.turn, body.flag, body.answer, body.transcript)
    except LabelError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    labels = upsert(call.get("labels") or [], label)
    await CallRepo.save(call_id, labels=labels)
    return {"label": label, "labels": labels}


@router.delete("/calls/{call_id}/labels", dependencies=_admin)
async def delete_label(call_id: str, turn: int = Query(..., ge=0), flag: str = Query(...)):
    call = await _call_or_404(call_id)
    labels = remove(call.get("labels") or [], turn, flag)
    await CallRepo.save(call_id, labels=labels)
    return {"labels": labels}
