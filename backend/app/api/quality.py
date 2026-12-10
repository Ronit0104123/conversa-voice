"""
Quality endpoints for the Studio: an agent's flag rates and turn-taking
waits across its recent calls, how well speech recognition did on the
turns reviewers corrected (with keyterm suggestions), and re-running the
flags on a stored call (after the rules change, or for calls made before
flags existed).
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request

from app.agents.repo import AgentRepo
from app.api.auth import is_admin, require_admin, require_viewer
from app.core.store import CallRepo, init_db
from app.quality import asr_metrics, keyterms
from app.quality.flags import summarize
from app.quality.second_pass import all_flags
from app.quality.report import quality_report

router = APIRouter(prefix="/api", tags=["quality"])


async def _db_ready() -> None:
    await init_db()


@router.get("/agents/{agent_id}/quality", dependencies=[Depends(require_viewer), Depends(_db_ready)])
async def agent_quality(agent_id: str, limit: int = 200):
    """Flag rates per caller turn and turn-taking waits, overall and per version."""
    return quality_report(await CallRepo.quality_rows(agent_id, max(1, min(limit, 1000))))


@router.get("/agents/{agent_id}/asr", dependencies=[Depends(require_viewer), Depends(_db_ready)])
async def agent_asr(agent_id: str, request: Request):
    """The live transcripts scored against reviewers' corrections (WER and
    entity accuracy), and keyterms those corrections suggest. Examples quote
    callers, so only admins get them."""
    agent = await AgentRepo.get(agent_id)
    if agent is None:
        raise HTTPException(status_code=404, detail="Agent not found")
    calls = await CallRepo.labelled_rows(agent_id)
    suggestions = keyterms.suggest(calls, agent.config)
    if not is_admin(request):
        suggestions = [{k: v for k, v in s.items() if k != "examples"} for s in suggestions]
    return {
        "keyterms": agent.config.stt.keyterms,
        "live": asr_metrics.live_score(calls, agent.config.stt.keyterms),
        "second_pass": asr_metrics.second_pass_score(calls, agent.config.stt.keyterms),
        "suggestions": suggestions,
    }


@router.post("/calls/{call_id}/flags", dependencies=[Depends(require_admin), Depends(_db_ready)])
async def reflag_call(call_id: str):
    call = await CallRepo.get(call_id)
    if call is None:
        raise HTTPException(status_code=404, detail="Call not found")
    flags = all_flags(call.turn_log or {}, call.get("asr_check"))
    quality = summarize(call.turn_log or {}, flags)
    await CallRepo.save(call_id, flags=flags, quality=quality)
    return {"flags": flags, "quality": quality}
