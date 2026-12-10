"""
Tests in the Studio: each agent's eval suite (simulated callers with
expectations, app/evals/) and its runs.

A run calls the LLM for both sides of every simulated call, a few seconds
each, so it runs in the background: POST starts it, the run document
records progress and then the full report, every transcript included.
"""
from __future__ import annotations

import asyncio
from typing import Any, Dict, List, Optional, Set

import structlog
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app import llm
from app.agents.repo import AgentRepo
from app.agents.schema import AgentConfig
from app.api.auth import require_admin, require_viewer
from app.config import get_secrets
from app.core.store import init_db
from app.evals.runner import RunResult, run_suite
from app.evals.scenarios import Suite, parse_suite, template_suite_for, template_suites
from app.evals.store import EvalRunRepo, EvalSuiteRepo

log = structlog.get_logger()
router = APIRouter(prefix="/api", tags=["evals"])

MAX_SUITE_CHARS = 100_000
MAX_SCENARIOS = 50
MAX_RUNS = 5

chat_fn = llm.chat  # both sides of a simulated call; replaced in tests
_running: Dict[str, str] = {}  # agent id -> id of its run in progress
_tasks: Set[asyncio.Task] = set()


async def _db_ready() -> None:
    await init_db()


admin = [Depends(require_admin), Depends(_db_ready)]
viewer = [Depends(require_viewer), Depends(_db_ready)]


def llm_ready() -> bool:
    return bool(get_secrets().key_for("openai"))


async def _agent(agent_id: str):
    agent = await AgentRepo.get(agent_id)
    if agent is None:
        raise HTTPException(status_code=404, detail="Agent not found")
    return agent


def _check(agent_id: str, text: str) -> Suite:
    """The suite in `text`, or a 422 saying what's wrong with it."""
    if len(text) > MAX_SUITE_CHARS:
        raise HTTPException(status_code=422, detail=f"The suite is over {MAX_SUITE_CHARS:,} characters.")
    try:
        suite = parse_suite(text)
    except Exception as exc:  # YAML syntax or schema errors, shown to the editor as-is
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if suite.agent_id != agent_id:
        raise HTTPException(status_code=422, detail=f"Point the suite at this agent: agent_id: {agent_id}")
    if len(suite.scenarios) > MAX_SCENARIOS:
        raise HTTPException(status_code=422, detail=f"At most {MAX_SCENARIOS} scenarios.")
    return suite


def _suite_view(stored: Dict[str, Any]) -> Dict[str, Any]:
    view = {"yaml": stored["yaml"], "updated_at": stored.get("updated_at")}
    try:
        suite = parse_suite(stored["yaml"])
    except Exception as exc:
        return {**view, "error": str(exc), "scenarios": []}
    return {
        **view,
        "suite": suite.suite,
        "runs": suite.runs,
        "max_turns": suite.max_turns,
        "scenarios": [s.model_dump(mode="json") for s in suite.scenarios],
    }


def _run_view(run: Dict[str, Any]) -> Dict[str, Any]:
    # A run this process isn't running was cut short by a restart.
    if run.get("status") == "running" and _running.get(run["agent_id"]) != run["id"]:
        run = {**run, "status": "interrupted"}
    return run


@router.get("/agents/{agent_id}/evals", dependencies=viewer)
async def agent_evals(agent_id: str):
    await _agent(agent_id)
    stored = await EvalSuiteRepo.get(agent_id)
    return {
        "suite": _suite_view(stored) if stored else None,
        "templates": template_suites(),
        "runs": [_run_view(r) for r in await EvalRunRepo.recent(agent_id)],
        "llm_ready": llm_ready(),
    }


class SuiteBody(BaseModel):
    yaml: str


@router.put("/agents/{agent_id}/evals/suite", dependencies=admin)
async def save_suite(agent_id: str, body: SuiteBody):
    await _agent(agent_id)
    _check(agent_id, body.yaml)
    await EvalSuiteRepo.save(agent_id, body.yaml)
    return _suite_view(await EvalSuiteRepo.get(agent_id) or {"yaml": body.yaml})


class ImportBody(BaseModel):
    template: str


async def import_template_suite(agent_id: str, template: str) -> bool:
    text = template_suite_for(template, agent_id)
    if text is None:
        return False
    await EvalSuiteRepo.save(agent_id, text)
    return True


@router.post("/agents/{agent_id}/evals/suite/import", dependencies=admin)
async def import_suite(agent_id: str, body: ImportBody):
    """Start from a template's suite, pointed at this agent."""
    await _agent(agent_id)
    if not await import_template_suite(agent_id, body.template):
        raise HTTPException(status_code=404, detail=f"No starter suite for {body.template}")
    return _suite_view(await EvalSuiteRepo.get(agent_id) or {})


class RunBody(BaseModel):
    runs: int = Field(default=1, ge=1, le=MAX_RUNS)
    only: Optional[List[str]] = None


async def start_run(
    agent_id: str, version: int, suite: Suite, config: AgentConfig, *, runs: int, only: Optional[List[str]] = None, **fields: Any
) -> Dict[str, Any]:
    """Start a suite run in the background and return its document."""
    scenarios = [s for s in suite.scenarios if not only or s.id in only]
    run_id = await EvalRunRepo.create(agent_id, version, len(scenarios) * runs, runs=runs, **fields)
    _running[agent_id] = run_id

    async def execute() -> None:
        done = passed = 0

        async def tick(result: RunResult) -> None:
            nonlocal done, passed
            done, passed = done + 1, passed + result.passed
            await EvalRunRepo.progress(run_id, done, passed)

        try:
            report = await run_suite(
                suite, runs=runs, only=only, config=config, agent_label=f"agent:{agent_id} v{version}", chat_fn=chat_fn, on_result=tick
            )
            await EvalRunRepo.finish(run_id, status="done", pass_rate=round(report.pass_rate(), 3), report=report.to_dict())
        except Exception as exc:  # a failed run must not stay "running"
            log.exception("eval_run_failed", agent_id=agent_id, run_id=run_id)
            await EvalRunRepo.finish(run_id, status="failed", error=str(exc) or type(exc).__name__)
        finally:
            _running.pop(agent_id, None)

    task = asyncio.create_task(execute())
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    return _run_view(await EvalRunRepo.get(run_id) or {})


async def ready_to_run(agent_id: str) -> Suite:
    """The agent's suite, or a 409 saying why it can't run now."""
    if not llm_ready():
        raise HTTPException(status_code=409, detail="Tests call the LLM for both sides: set OPENAI_API_KEY first.")
    if agent_id in _running:
        raise HTTPException(status_code=409, detail="A test run is already in progress for this agent.")
    stored = await EvalSuiteRepo.get(agent_id)
    if not stored:
        raise HTTPException(status_code=409, detail="This agent has no test suite yet.")
    return _check(agent_id, stored["yaml"])


@router.post("/agents/{agent_id}/evals/runs", status_code=202, dependencies=admin)
async def run_evals(agent_id: str, body: RunBody):
    """Run the agent's suite against its current version."""
    agent = await _agent(agent_id)
    suite = await ready_to_run(agent_id)
    if body.only and not any(s.id in body.only for s in suite.scenarios):
        raise HTTPException(status_code=422, detail="None of those scenarios are in the suite.")
    return await start_run(agent_id, agent.version, suite, agent.config, runs=body.runs, only=body.only, kind="suite")


@router.get("/evals/runs/{run_id}", dependencies=viewer)
async def eval_run(run_id: str):
    run = await EvalRunRepo.get(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Run not found")
    return _run_view(run)
