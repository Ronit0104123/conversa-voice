"""
Tests in the Studio: each agent's eval suite (simulated callers with
expectations, app/evals/) and its runs.

A run calls the LLM for both sides of every simulated call, a few seconds
each, so it runs in the background: POST starts it, the run document
records progress and then the full report, every transcript included.

A run is in text (the agent's prompt and tools, no audio) or in voice: the
simulated caller speaks through the agent's real pipeline
(app/evals/voice/), in real time, and each call is saved under the "test"
channel. Voice needs the live speech-to-text and a voice for the caller.

From a run with failures, "improve" drafts a revised prompt and runs the
same scenarios on it (a "candidate" run, app/evals/improve.py); "apply"
saves the draft as a new version, only if it passed more and no scenario
got worse.
"""
from __future__ import annotations

import asyncio
import dataclasses
from typing import Any, Awaitable, Callable, Dict, List, Literal, Optional, Set, Tuple

import structlog
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app import llm
from app.agents.repo import AgentRepo
from app.agents.schema import AgentConfig
from app.api.auth import require_admin, require_viewer
from app.config import get_secrets, provider_mode
from app.core.store import init_db
from app.evals import improve
from app.evals.runner import RunResult, run_suite
from app.evals.scenarios import Suite, parse_suite, template_suite_for, template_suites
from app.evals.store import EvalRunRepo, EvalSuiteRepo
from app.evals.voice import speech
from app.evals.voice.suite import run_voice_suite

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


def voice_blocker() -> Optional[str]:
    """Why voice tests can't run here, or None."""
    if provider_mode("stt", "deepgram") != "live":
        return "Voice tests need the live speech-to-text: set DEEPGRAM_API_KEY (and don't run in mock mode)."
    if speech.provider() is None:
        return "Voice tests need a voice for the caller: set AZURE_SPEECH_KEY or OPENAI_API_KEY."
    return None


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
        "voice": {"blocker": voice_blocker(), "caller_voice": speech.provider()},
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


Mode = Literal["text", "voice"]


class RunBody(BaseModel):
    runs: int = Field(default=1, ge=1, le=MAX_RUNS)
    only: Optional[List[str]] = None
    mode: Mode = "text"


async def _simulate(
    run_id: str, agent, suite: Suite, config: AgentConfig, runs: int, only: Optional[List[str]], mode: Mode,
    counted: Tuple[int, int] = (0, 0),
) -> Dict[str, Any]:
    """Run the suite on `config` (the agent's, or a draft), recording progress
    on the run; `counted` is the calls already done and passed on it."""
    done, passed = counted

    async def tick(result: RunResult) -> None:
        nonlocal done, passed
        done, passed = done + 1, passed + result.passed
        await EvalRunRepo.progress(run_id, done, passed)

    if mode == "voice":
        record = dataclasses.replace(agent, config=config)
        report = await run_voice_suite(record, suite, runs=runs, only=only, chat_fn=chat_fn, on_result=tick)
    else:
        label = f"agent:{agent.id} v{agent.version}"
        report = await run_suite(suite, runs=runs, only=only, config=config, agent_label=label, chat_fn=chat_fn, on_result=tick)
    return report.to_dict()


async def _launch(agent_id: str, version: int, total: int, work: Callable[[str], Awaitable[Dict[str, Any]]], **fields: Any) -> Dict[str, Any]:
    """Create the run document, then do `work(run_id)` in the background;
    what it returns is saved on the run when it's done."""
    run_id = await EvalRunRepo.create(agent_id, version, total, **fields)
    _running[agent_id] = run_id

    async def execute() -> None:
        try:
            await EvalRunRepo.finish(run_id, status="done", **await work(run_id))
        except Exception as exc:  # a failed run must not stay "running"
            log.exception("eval_run_failed", agent_id=agent_id, run_id=run_id)
            await EvalRunRepo.finish(run_id, status="failed", error=str(exc) or type(exc).__name__)
        finally:
            _running.pop(agent_id, None)

    task = asyncio.create_task(execute())
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    return _run_view(await EvalRunRepo.get(run_id) or {})


def _total(suite: Suite, runs: int, only: Optional[List[str]]) -> int:
    return sum(1 for s in suite.scenarios if not only or s.id in only) * runs


async def ready_to_run(agent_id: str, mode: Mode = "text") -> Suite:
    """The agent's suite, or a 409 saying why it can't run now."""
    if not llm_ready():
        raise HTTPException(status_code=409, detail="Tests call the LLM for both sides: set OPENAI_API_KEY first.")
    if mode == "voice" and (blocker := voice_blocker()):
        raise HTTPException(status_code=409, detail=blocker)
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
    suite = await ready_to_run(agent_id, body.mode)
    unknown = set(body.only or []) - {s.id for s in suite.scenarios}
    if unknown:
        raise HTTPException(status_code=422, detail=f"Unknown scenarios: {', '.join(sorted(unknown))}")

    async def work(run_id: str) -> Dict[str, Any]:
        report = await _simulate(run_id, agent, suite, agent.config, body.runs, body.only, body.mode)
        return {"pass_rate": report["pass_rate"], "report": report}

    total = _total(suite, body.runs, body.only)
    return await _launch(agent_id, agent.version, total, work, kind="suite", mode=body.mode, runs=body.runs, only=body.only)


@router.get("/evals/runs/{run_id}", dependencies=viewer)
async def eval_run(run_id: str):
    run = await EvalRunRepo.get(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Run not found")
    return _run_view(run)


async def _finished(run_id: str, kind: str) -> Dict[str, Any]:
    run = await EvalRunRepo.get(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Run not found")
    if run.get("kind") != kind or run.get("status") != "done":
        raise HTTPException(status_code=409, detail="That needs a finished " + ("test run." if kind == "suite" else "draft run."))
    return run


async def _same_version(run: Dict[str, Any]):
    agent = await _agent(run["agent_id"])
    if agent.version != run["agent_version"]:
        raise HTTPException(
            status_code=409, detail=f"The agent changed since this run (v{run['agent_version']} → v{agent.version}). Run the tests again."
        )
    return agent


@router.post("/evals/runs/{run_id}/improve", status_code=202, dependencies=admin)
async def improve_prompt(run_id: str):
    """Draft a revised prompt from this run's failures and test it."""
    base = await _finished(run_id, "suite")
    if not improve.failed_calls(base["report"]):
        raise HTTPException(status_code=409, detail="Everything passed in this run: nothing to improve.")
    agent = await _same_version(base)
    agent_id, version = agent.id, agent.version
    mode: Mode = base.get("mode") or "text"  # judged the way the failures were found
    suite = await ready_to_run(agent_id, mode)
    runs, only = base.get("runs") or 1, base.get("only")

    async def work(candidate_id: str) -> Dict[str, Any]:
        proposal = await improve.propose(agent.config, suite, base["report"], chat_fn=chat_fn)
        draft = {"system_prompt": proposal.system_prompt, "diagnosis": proposal.diagnosis, "changes": proposal.changes, "model": improve.model_name()}
        await EvalRunRepo.update(candidate_id, phase="testing", candidate=draft)
        config = agent.config.model_copy(update={"system_prompt": proposal.system_prompt}, deep=True)
        report = await _simulate(candidate_id, agent, suite, config, runs, only, mode)
        comparison = improve.compare(base["report"], report)
        recheck = improve.to_recheck(comparison)
        if recheck:
            comparison = await _recheck(candidate_id, agent, suite, config, runs, recheck, mode, comparison)
        return {"pass_rate": report["pass_rate"], "report": report, "comparison": comparison}

    return await _launch(
        agent_id, version, _total(suite, runs, only), work,
        kind="candidate", mode=mode, phase="drafting", baseline_run_id=run_id, runs=runs, only=only,
    )


async def _recheck(
    run_id: str, agent, suite: Suite, draft: AgentConfig, runs: int, scenarios: List[str], mode: Mode,
    comparison: Dict[str, Any],
) -> Dict[str, Any]:
    """Run the scenarios that dipped again on the current prompt and on the
    draft, and judge again: the dip counts only if it happens again."""
    run = await EvalRunRepo.get(run_id) or {}
    progress = run.get("progress") or {}
    done, passed = progress.get("done", 0), progress.get("passed", 0)
    extra = 2 * runs * sum(1 for s in suite.scenarios if s.id in scenarios)
    await EvalRunRepo.update(run_id, phase="rechecking", **{"progress.total": progress.get("total", 0) + extra})
    again_before = await _simulate(run_id, agent, suite, agent.config, runs, scenarios, mode, (done, passed))
    stats = again_before["scenarios"].values()
    counted = (done + sum(s["runs"] for s in stats), passed + sum(s["passed"] for s in stats))
    again_after = await _simulate(run_id, agent, suite, draft, runs, scenarios, mode, counted)
    return improve.rejudge(comparison, again_before, again_after)


@router.post("/evals/runs/{run_id}/apply", dependencies=admin)
async def apply_draft(run_id: str):
    """Save a tested draft prompt as the agent's new version."""
    run = await _finished(run_id, "candidate")
    if (run.get("comparison") or {}).get("verdict") != "better":
        raise HTTPException(status_code=409, detail="Only a draft that passed more, with no scenario worse, can be applied.")
    if run.get("applied_version"):
        raise HTTPException(status_code=409, detail=f"Already applied as v{run['applied_version']}.")
    agent = await _same_version(run)
    config = agent.config.model_copy(update={"system_prompt": run["candidate"]["system_prompt"]}, deep=True)
    updated = await AgentRepo.update(agent.id, config=config)
    await EvalRunRepo.update(run_id, applied_version=updated.version)
    return {"version": updated.version}
