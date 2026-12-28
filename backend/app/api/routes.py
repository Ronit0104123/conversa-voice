"""
Conversa — REST API for the website and the Studio.

Mounted on the Pipecat runner's FastAPI app (see app/server.py) so one process
serves WebRTC signalling, phone media streams and this API.

Public: health, the landing-page demo agent and the built-in demo tools. Everything else (agents, prompts, calls, transcripts,
stats) needs the admin token.
"""
from __future__ import annotations

import re
import statistics
from collections import Counter
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from app.agents.catalog import build_catalog
from app.agents.prompting import render_first_message, render_system_prompt
from app.agents.repo import AgentRecord, AgentRepo, clean_phone_numbers, phone_key
from app.agents.schema import AgentConfig, template_variables
from app.agents.templates import DEMO_AGENT_ID, TEMPLATES, get_template
from app.agents.turn_models import available as available_turn_models
from app.agents.turn_models import switch_refusal
from app.analysis import analyze_call
from app.api import datasets, demo_tools, evals, public, quality, recordings, review, tuning
from app.api.auth import is_admin, public_studio, require_admin, require_viewer
from app.config import get_app_config, get_models_config, stack_summary
from app.core.store import CallRepo, Doc, init_db
from app.evals import store as eval_store

api = APIRouter(prefix="/api")


async def _db_ready() -> None:
    await init_db()


# Auth first, so a rejected request never touches the database.
admin = [Depends(require_admin), Depends(_db_ready)]
viewer = [Depends(require_viewer), Depends(_db_ready)]
ready = [Depends(_db_ready)]


def _iso(dt: Optional[datetime]) -> Optional[str]:
    return dt.isoformat() if dt else None


def _limit(limit: int) -> int:
    return max(1, min(limit, 200))


# ── Stack helpers ─────────────────────────────────────────────────────────────

def _defaults(service: str, provider: str) -> Dict[str, Any]:
    return get_models_config().provider_config(service, provider) or {}


def resolved_stack(config: AgentConfig) -> Dict[str, Dict[str, Any]]:
    """The agent's providers with models.yaml defaults filled in (no secrets)."""
    stt, tts = _defaults("stt", config.stt.provider), _defaults("tts", config.tts.provider)
    return {
        "stt": {"provider": config.stt.provider, "model": stt.get("model"), "language": stt.get("language")},
        "llm": {"provider": config.llm.provider, "model": config.llm.model},
        "tts": {"provider": config.tts.provider, "model": tts.get("model"), "voice": config.tts.voice or tts.get("voice"), "language": tts.get("language")},
    }


def _stack_labels(config: AgentConfig) -> Dict[str, str]:
    """Compact one-line labels for the agent list: "openai:gpt-4.1-mini"."""
    s = resolved_stack(config)

    def label(provider: str, detail: Optional[str]) -> str:
        return f"{provider}:{detail}" if detail else provider

    return {
        "stt": s["stt"]["provider"],
        "llm": label(s["llm"]["provider"], s["llm"]["model"]),
        "tts": label(s["tts"]["provider"], s["tts"]["voice"]),
    }


# ── Agent views ───────────────────────────────────────────────────────────────

def _agent_summary(a: AgentRecord, calls: int = 0) -> Dict[str, Any]:
    return {
        "id": a.id,
        "name": a.name,
        "description": a.description,
        "version": a.version,
        "is_public": a.is_public,
        "phone_numbers": a.phone_numbers,
        "archived": a.archived,
        "updated_at": _iso(a.updated_at),
        "created_at": _iso(a.created_at),
        "stack": _stack_labels(a.config),
        "calls": calls,
    }


async def _agent_detail(a: AgentRecord) -> Dict[str, Any]:
    calls = (await CallRepo.counts_by_agent()).get(a.id, 0)
    return {**_agent_summary(a, calls), "config": a.config.model_dump(mode="json")}


async def _agent_or_404(agent_id: str) -> AgentRecord:
    agent = await AgentRepo.get(agent_id)
    if agent is None:
        raise HTTPException(status_code=404, detail="Agent not found")
    return agent


async def _check_phone_numbers(numbers: List[str], agent_id: Optional[str] = None) -> List[str]:
    """Clean the list; 422 on a malformed number, 409 if another live agent has it."""
    for number in (str(n).strip() for n in numbers):
        if number and (not re.fullmatch(r"\+?[\d\s().-]+", number) or len(re.sub(r"\D", "", number)) < 7):
            raise HTTPException(status_code=422, detail=f"Invalid phone number: {number}")
    cleaned = clean_phone_numbers(numbers)
    taken = {
        phone_key(n): other.name
        for other in await AgentRepo.list()
        if other.id != agent_id
        for n in other.phone_numbers
    }
    for number in cleaned:
        if phone_key(number) in taken:
            raise HTTPException(
                status_code=409, detail=f"{number} is already assigned to the agent \"{taken[phone_key(number)]}\""
            )
    return cleaned


# ── Public ────────────────────────────────────────────────────────────────────

@api.get("/health")
async def health():
    return {"status": "ok"}


@api.get("/config")
async def config():
    """Server defaults and feature flags (key-free, safe for the browser)."""
    return {"stack": stack_summary(), "features": get_app_config().features}


@api.get("/public/studio")
async def studio_mode(request: Request):
    """Lets the Studio UI decide between read-only browsing and the sign-in screen."""
    return {"public_read_only": public_studio(), "admin": is_admin(request)}


@api.get("/public/demo", dependencies=ready)
async def public_demo():
    """The landing page's demo agent: who it is and what it runs on (no prompt)."""
    agent = await AgentRepo.get(DEMO_AGENT_ID)
    if agent is None or agent.archived or not agent.is_public:
        raise HTTPException(status_code=404, detail="Demo agent unavailable")
    return {
        "agent_id": agent.id,
        "name": agent.name,
        "agent_name": agent.config.agent_name,
        "stack": resolved_stack(agent.config),
    }


# ── Catalog & templates ───────────────────────────────────────────────────────

@api.get("/catalog", dependencies=viewer)
async def catalog():
    # Key checks may probe the local Ollama app over HTTP; keep that off the event loop.
    return await run_in_threadpool(build_catalog)


@api.get("/turn-models", dependencies=viewer)
async def turn_models():
    """Smart Turn models: the bundled one and the retrained ones, and whether each may go live."""
    return {"models": await run_in_threadpool(available_turn_models)}


@api.get("/templates", dependencies=viewer)
async def templates():
    return {
        "templates": [
            {
                "id": t["id"],
                "name": t["name"],
                "description": t["description"],
                "category": t["category"],
                "config": t["config"].model_dump(mode="json"),
            }
            for t in TEMPLATES
        ]
    }


# ── Agents ────────────────────────────────────────────────────────────────────

class AgentCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=1000)
    template_id: Optional[str] = None
    config: Optional[AgentConfig] = None


class AgentUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=120)
    description: Optional[str] = Field(default=None, max_length=1000)
    config: Optional[AgentConfig] = None
    is_public: Optional[bool] = None
    phone_numbers: Optional[List[str]] = None
    archived: Optional[bool] = None


@api.get("/agents", dependencies=viewer)
async def list_agents(include_archived: bool = False):
    counts = await CallRepo.counts_by_agent()
    agents = await AgentRepo.list(include_archived=include_archived)
    return {"agents": [_agent_summary(a, counts.get(a.id, 0)) for a in agents]}


async def _check_turn_model(config: Optional[AgentConfig], current: str = "", agent_id: Optional[str] = None) -> None:
    """A retrained Smart Turn model is saved only if it beat the one the agent runs."""
    if config is None:
        return
    why = await run_in_threadpool(switch_refusal, config.turn_taking.smart_turn_model, current, agent_id)
    if why:
        raise HTTPException(status_code=422, detail=f"{config.turn_taking.smart_turn_model} can't go live: {why}.")


@api.post("/agents", status_code=201, dependencies=admin)
async def create_agent(body: AgentCreate):
    config = body.config
    if config is None:
        template = get_template(body.template_id or "blank")
        if template is None:
            raise HTTPException(status_code=422, detail=f"Unknown template: {body.template_id}")
        config = template["config"]
    await _check_turn_model(config)
    agent = await AgentRepo.create(body.name.strip(), body.description, config=config)
    if body.template_id and body.config is None:
        await evals.import_template_suite(agent.id, body.template_id)  # its starter tests, if it has some
    return await _agent_detail(agent)


@api.get("/agents/{agent_id}", dependencies=viewer)
async def get_agent(agent_id: str):
    return await _agent_detail(await _agent_or_404(agent_id))


@api.put("/agents/{agent_id}", dependencies=admin)
async def update_agent(agent_id: str, body: AgentUpdate):
    saved = await _agent_or_404(agent_id)
    await _check_turn_model(body.config, saved.config.turn_taking.smart_turn_model, agent_id)
    phone_numbers = (
        await _check_phone_numbers(body.phone_numbers, agent_id) if body.phone_numbers is not None else None
    )
    agent = await AgentRepo.update(
        agent_id,
        name=body.name.strip() if body.name is not None else None,
        description=body.description,
        config=body.config,
        is_public=body.is_public,
        phone_numbers=phone_numbers,
        archived=body.archived,
    )
    if agent is None:
        raise HTTPException(status_code=404, detail="Agent not found")
    return await _agent_detail(agent)


@api.delete("/agents/{agent_id}", dependencies=admin)
async def delete_agent(agent_id: str):
    if agent_id == DEMO_AGENT_ID:
        raise HTTPException(status_code=409, detail="The demo agent can't be deleted (it powers the landing page). Edit it instead.")
    if not await AgentRepo.delete(agent_id):
        raise HTTPException(status_code=404, detail="Agent not found")
    await eval_store.delete_for_agent(agent_id)
    return {"ok": True}


@api.post("/agents/{agent_id}/duplicate", status_code=201, dependencies=admin)
async def duplicate_agent(agent_id: str):
    source = await _agent_or_404(agent_id)
    copy = await AgentRepo.create(
        f"{source.name} (copy)"[:120], source.description, config=source.config.model_copy(deep=True)
    )
    return await _agent_detail(copy)


@api.get("/agents/{agent_id}/versions", dependencies=viewer)
async def agent_versions(agent_id: str):
    await _agent_or_404(agent_id)
    return {
        "versions": [
            {"version": v["version"], "created_at": _iso(v["created_at"])} for v in await AgentRepo.versions(agent_id)
        ]
    }


@api.get("/agents/{agent_id}/versions/{version}", dependencies=viewer)
async def agent_version(agent_id: str, version: int):
    config = await AgentRepo.get_version(agent_id, version)
    if config is None:
        raise HTTPException(status_code=404, detail="Version not found")
    return {"version": version, "config": config.model_dump(mode="json")}


@api.get("/agents/{agent_id}/prompt", dependencies=viewer)
async def agent_prompt(agent_id: str):
    """Exactly what the LLM will see at the start of a call made now."""
    config = (await _agent_or_404(agent_id)).config
    texts = (config.system_prompt, config.first_message, config.knowledge)
    return {
        "system_prompt": render_system_prompt(config),
        "first_message": render_first_message(config),
        "variables": list(dict.fromkeys(v for t in texts for v in template_variables(t))),
    }


# ── Calls ─────────────────────────────────────────────────────────────────────

def _without_arguments(data: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Tool arguments can hold an address or a name: admins only."""
    if not isinstance(data, dict) or "arguments" not in data:
        return data
    return {k: v for k, v in data.items() if k != "arguments"}


def _mask(number: Optional[str]) -> Optional[str]:
    return f"•••{number[-2:]}" if number else number


def _call_summary(c: Doc, agent_names: Dict[str, str], full: bool = True) -> Dict[str, Any]:
    metrics, usage = c.metrics or {}, c.usage or {}
    return {
        "id": c.id,
        "agent_id": c.agent_id,
        "agent_name": agent_names.get(c.agent_id or ""),
        "agent_version": c.agent_version,
        "started_at": _iso(c.started_at),
        "ended_at": _iso(c.ended_at),
        "channel": c.channel,
        "caller_number": c.caller_number if full else _mask(c.caller_number),
        "outcome": c.outcome,
        "stages": [s.get("code") for s in (c.stages or []) if isinstance(s, dict)],
        "duration_secs": c.duration_secs,
        "turn_count": c.turn_count,
        "latency_p50_ms": metrics.get("p50_ms"),
        "latency_p95_ms": metrics.get("p95_ms"),
        "estimated_cost_usd": usage.get("cost_usd"),
        "stack": c.stack or {},
        "analysis_outcome": (c.analysis or {}).get("outcome"),
        "flag_count": len(c.flags or []),
    }


async def _agent_names() -> Dict[str, str]:
    return {a.id: a.name for a in await AgentRepo.list(include_archived=True)}


@api.get("/calls", dependencies=viewer)
async def list_calls(request: Request, agent_id: Optional[str] = None, limit: int = 50):
    names, full = await _agent_names(), is_admin(request)
    calls = await CallRepo.recent(limit=_limit(limit), agent_id=agent_id or None)
    return {"calls": [_call_summary(c, names, full) for c in calls]}


@api.get("/calls/{call_id}", dependencies=viewer)
async def get_call(call_id: str, request: Request):
    """The full call report: stages, transcript, per-stage latency, usage."""
    call = await CallRepo.get(call_id)
    if call is None:
        raise HTTPException(status_code=404, detail="Call not found")
    metrics = call.metrics or {}
    latency: Dict[str, Any] = {"user_to_bot": metrics.get("p50_ms")}
    latency.update(metrics.get("stages") or {})
    full = is_admin(request)
    return {
        "call": _call_summary(call, await _agent_names(), full),
        "stages": call.stages or [],
        "transcript": [
            {
                "id": i,
                "role": line.get("role"),
                "text": line.get("text"),
                "data": line.get("data") if full else _without_arguments(line.get("data")),
                "interrupted": bool(line.get("interrupted")),
                "created_at": line.get("at"),
            }
            for i, line in enumerate(call.transcript or [])
        ],
        "latency": latency,
        "turn_latencies_ms": metrics.get("user_to_bot_ms") or [],
        "turn_breakdowns": metrics.get("turn_breakdowns") or [],
        "usage": call.usage or {},
        "analysis": call.analysis,
        # Admins only: the audio itself is served by app/api/recordings.py.
        "recording": call.recording if full else None,
        # When each side spoke and how each caller turn ended (app/quality/turn_log.py).
        "turn_log": call.turn_log or {"turns": [], "agent_speech": []},
        "flags": call.flags or [],
        "quality": call.quality or {},
        "labels": call.labels or [],
    }


@api.post("/calls/{call_id}/analyze", dependencies=admin)
async def reanalyze_call(call_id: str):
    """Run the agent's current post-call analysis on a stored call again,
    e.g. after editing the analysis fields."""
    call = await CallRepo.get(call_id)
    if call is None:
        raise HTTPException(status_code=404, detail="Call not found")
    agent = await AgentRepo.get(call.agent_id or "")
    if agent is None:
        raise HTTPException(status_code=404, detail="The call's agent no longer exists")
    if not agent.config.analysis.enabled:
        raise HTTPException(status_code=422, detail="Turn on post-call analysis for this agent first.")
    analysis = await analyze_call(agent.config, call.transcript or [])
    if analysis is None:
        raise HTTPException(status_code=502, detail="Analysis failed: no conversation, or the model didn't answer.")
    await CallRepo.save(call_id, analysis=analysis)
    return {"analysis": analysis}


@api.get("/stats", dependencies=viewer)
async def stats(agent_id: Optional[str] = None):
    calls = await CallRepo.all_for_stats(agent_id=agent_id or None)
    finished = [c for c in calls if c.ended_at]
    p50s = [c.p50 for c in finished if c.p50]
    durations = [c.duration_secs for c in finished if c.duration_secs]
    today = datetime.now(timezone.utc).date()

    def utc_day(dt: datetime):
        return (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).astimezone(timezone.utc).date()

    return {
        "total_calls": len(calls),
        "calls_today": sum(1 for c in calls if c.started_at and utc_day(c.started_at) == today),
        "outcomes": dict(Counter(c.outcome or "in_progress" for c in calls)),
        "median_latency_ms": round(statistics.median(p50s), 1) if p50s else None,
        "avg_duration_secs": round(statistics.mean(durations), 1) if durations else None,
        "total_cost_usd": round(sum(c.cost or 0 for c in calls), 4),
        "agents": len(await AgentRepo.list()),
    }


# One router for the app to mount (app/server.py, app/api/main.py): the /api
# routes above plus the public built-in demo tools and the landing page's public data.
router = APIRouter()
router.include_router(api)
router.include_router(demo_tools.router)
router.include_router(public.router)
router.include_router(recordings.router)
router.include_router(quality.router)
router.include_router(review.router)
router.include_router(datasets.router)
router.include_router(tuning.router)
router.include_router(evals.router)
