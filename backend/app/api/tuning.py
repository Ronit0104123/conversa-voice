"""
Turn-settings tuning for the Studio: replay an agent's recorded calls under
other VAD stop / Smart Turn wait settings (app/quality/turn_tuning.py), show
what each would have done, and apply the suggested one as a new version.

A run takes about a second per call (Smart Turn's verdicts dominate), so it
runs in the background: POST starts it, GET reports progress and then the
result, which is kept per agent until the next run.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any, Dict

import structlog
from fastapi import APIRouter, Depends, HTTPException
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel

from app.agents.repo import AgentRepo
from app.agents.schema import TurnTakingConfig
from app.agents.turns import effective_end_of_turn
from app.api.auth import require_admin, require_viewer
from app.core.store import CallRepo, TurnTuningRepo, init_db
from app.quality import turn_tuning
from app.quality.turn_log import on_recording_clock

log = structlog.get_logger()
router = APIRouter(prefix="/api/agents/{agent_id}/turn-tuning", tags=["quality"])

_running: Dict[str, Dict[str, Any]] = {}  # agent id -> {"progress", "task"}


async def _db_ready() -> None:
    await init_db()


async def _agent(agent_id: str):
    agent = await AgentRepo.get(agent_id)
    if agent is None:
        raise HTTPException(status_code=404, detail="Agent not found")
    return agent


def _status(agent_id: str) -> Dict[str, Any]:
    job = _running[agent_id]
    return {"status": "running", "progress": dict(job["progress"]), "started_at": job["started_at"]}


@router.get("", dependencies=[Depends(require_viewer), Depends(_db_ready)])
async def tuning_status(agent_id: str):
    """{status: idle | running | done | failed, progress?, result?, error?}"""
    if agent_id in _running:
        return _status(agent_id)
    return await TurnTuningRepo.get(agent_id) or {"status": "idle"}


async def _run(agent_id: str, version: int, cfg: TurnTakingConfig, calls) -> None:
    job = _running[agent_id]

    def progress(done: int, total: int) -> None:
        job["progress"] = {"done": done, "total": total}

    try:
        result = await run_in_threadpool(turn_tuning.run, calls, cfg, progress)
        await TurnTuningRepo.save(agent_id, status="done", result={**result, "agent_version": version})
    except Exception as exc:  # a broken recording must not leave the job stuck
        log.exception("turn_tuning_failed", agent_id=agent_id)
        await TurnTuningRepo.save(agent_id, status="failed", error=str(exc) or type(exc).__name__)
    finally:
        _running.pop(agent_id, None)


@router.post("", status_code=202, dependencies=[Depends(require_admin), Depends(_db_ready)])
async def start_tuning(agent_id: str, limit: int = turn_tuning.MAX_CALLS):
    """Replay the agent's newest recorded calls under the settings grid."""
    agent = await _agent(agent_id)
    cfg = agent.config.turn_taking
    if effective_end_of_turn(cfg) != "smart_turn":
        raise HTTPException(status_code=409, detail="This agent ends turns on silence; tuning replays Smart Turn.")
    if agent_id in _running:
        raise HTTPException(status_code=409, detail="Already running")
    rows = await CallRepo.recorded_rows(agent_id, limit=max(1, min(limit, 200)))
    calls = [c for c in rows if on_recording_clock(c.get("turn_log") or {})]
    if not calls:
        raise HTTPException(status_code=409, detail="No recorded calls to replay yet. Turn on call recording and make some calls.")
    _running[agent_id] = {
        "progress": {"done": 0, "total": len(calls)},
        "started_at": datetime.now(timezone.utc).isoformat(),
    }
    _running[agent_id]["task"] = asyncio.create_task(_run(agent_id, agent.version, cfg, calls))
    return _status(agent_id)


class ApplyBody(BaseModel):
    vad_stop_secs: float
    smart_turn_max_wait_secs: float


@router.post("/apply", dependencies=[Depends(require_admin), Depends(_db_ready)])
async def apply_setting(agent_id: str, body: ApplyBody):
    """Save the settings the last replay suggested as the agent's new version.
    Nothing else can be applied here: only they were shown to be better."""
    agent = await _agent(agent_id)
    result = (await TurnTuningRepo.get(agent_id) or {}).get("result") or {}
    best = result.get("suggestion")
    if not best or any(getattr(body, k) != best[k] for k in ApplyBody.model_fields):
        raise HTTPException(status_code=409, detail="Only the settings the last replay suggested can be applied.")
    if result.get("agent_version") != agent.version:
        raise HTTPException(status_code=409, detail="The agent changed since that replay. Replay its calls again first.")
    config = agent.config.model_copy(deep=True)
    config.turn_taking = TurnTakingConfig.model_validate({**config.turn_taking.model_dump(), **body.model_dump()})
    updated = await AgentRepo.update(agent_id, config=config)
    return {"version": updated.version, "turn_taking": updated.config.turn_taking.model_dump(mode="json")}
