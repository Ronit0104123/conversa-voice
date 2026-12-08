"""Run a suite: every scenario `runs` times, then aggregate."""
from __future__ import annotations

import asyncio
import statistics
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional

import httpx
from fastapi import FastAPI

from app import llm
from app.agents.schema import AgentConfig
from app.agents.templates import get_template, public_api_url
from app.analysis import analyze_call
from app.evals.checks import Check, evaluate
from app.evals.scenarios import Scenario, Suite
from app.evals.simulator import ChatFn, Simulation


class DemoToolsTransport(httpx.AsyncBaseTransport):
    """Sends calls to the built-in demo tools straight to an in-process app,
    so evals don't need the server running. Other URLs go to the network."""

    def __init__(self) -> None:
        from app.api import demo_tools

        app = FastAPI()
        app.include_router(demo_tools.router)
        self._local = httpx.ASGITransport(app=app)
        self._network = httpx.AsyncHTTPTransport()
        self._prefix = f"{public_api_url()}/api/demo-tools/"

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        transport = self._local if str(request.url).startswith(self._prefix) else self._network
        return await transport.handle_async_request(request)

    async def aclose(self) -> None:
        await self._network.aclose()


@dataclass
class RunResult:
    scenario: str
    run: int
    passed: bool
    checks: List[Dict[str, Any]]
    ended_by: str
    agent_turns: int
    tool_calls: List[Dict[str, Any]]
    analysis: Optional[Dict[str, Any]]
    transcript: List[Dict[str, Any]]
    agent_latencies_ms: List[float]
    seconds: float
    error: Optional[str] = None


@dataclass
class SuiteReport:
    suite: str
    agent: str
    model: str
    runs: List[RunResult] = field(default_factory=list)

    def by_scenario(self) -> Dict[str, List[RunResult]]:
        out: Dict[str, List[RunResult]] = {}
        for run in self.runs:
            out.setdefault(run.scenario, []).append(run)
        return out

    def pass_rate(self) -> float:
        return sum(r.passed for r in self.runs) / len(self.runs) if self.runs else 0.0

    def latency(self) -> Dict[str, Optional[float]]:
        values = sorted(v for r in self.runs for v in r.agent_latencies_ms)
        if not values:
            return {"p50_ms": None, "p95_ms": None}
        return {
            "p50_ms": round(statistics.median(values), 1),
            "p95_ms": values[min(len(values) - 1, int(len(values) * 0.95))],
        }

    def to_dict(self) -> Dict[str, Any]:
        return {
            "suite": self.suite,
            "agent": self.agent,
            "model": self.model,
            "pass_rate": round(self.pass_rate(), 3),
            "llm_latency": self.latency(),
            "scenarios": {
                name: {
                    "passed": sum(r.passed for r in runs),
                    "runs": len(runs),
                    "avg_agent_turns": round(statistics.mean(r.agent_turns for r in runs), 1),
                }
                for name, runs in self.by_scenario().items()
            },
            "runs": [asdict(r) for r in self.runs],
        }


async def resolve_config(suite: Suite) -> tuple[AgentConfig, str]:
    if suite.template:
        template = get_template(suite.template)
        if template is None:
            raise ValueError(f"unknown template {suite.template}")
        return template["config"], f"template:{suite.template}"
    from app.agents.repo import AgentRepo
    from app.core.store import init_db

    await init_db()
    agent = await AgentRepo.get(suite.agent_id or "")
    if agent is None:
        raise ValueError(f"agent {suite.agent_id} not found")
    return agent.config, f"agent:{agent.id} v{agent.version}"


async def run_scenario(
    config: AgentConfig,
    scenario: Scenario,
    run: int,
    *,
    max_turns: int,
    chat_fn: ChatFn = llm.chat,
    caller_provider: Optional[str] = None,
    caller_model: Optional[str] = None,
    transport: Optional[httpx.AsyncBaseTransport] = None,
) -> RunResult:
    started = time.perf_counter()
    sim = Simulation(
        config,
        scenario.caller,
        variables=scenario.variables,
        max_turns=max_turns,
        chat_fn=chat_fn,
        caller_provider=caller_provider,
        caller_model=caller_model,
        tool_transport=transport,
        call_id=f"eval-{scenario.id}-{run}",
    )
    convo = await sim.run()
    analysis = None
    if scenario.expect.analysis and not convo.error:
        analysis = await analyze_call(config, convo.transcript, sim.call["variables"])
    checks: List[Check] = evaluate(scenario.expect, convo, analysis)
    return RunResult(
        scenario=scenario.id,
        run=run,
        passed=all(c.passed for c in checks),
        checks=[asdict(c) for c in checks],
        ended_by=convo.ended_by,
        agent_turns=convo.agent_turns,
        tool_calls=[{"name": c.name, "arguments": c.arguments, "ok": c.ok} for c in convo.tool_calls],
        analysis=analysis,
        transcript=convo.transcript,
        agent_latencies_ms=convo.agent_latencies_ms,
        seconds=round(time.perf_counter() - started, 1),
        error=convo.error,
    )


async def run_suite(
    suite: Suite,
    *,
    runs: Optional[int] = None,
    only: Optional[List[str]] = None,
    concurrency: int = 3,
    chat_fn: ChatFn = llm.chat,
    caller_provider: Optional[str] = None,
    caller_model: Optional[str] = None,
    agent_provider: Optional[str] = None,
    agent_model: Optional[str] = None,
    on_result=None,
) -> SuiteReport:
    config, agent_label = await resolve_config(suite)
    if agent_provider or agent_model:
        # Same agent on a different model, for comparing models on one suite.
        llm_config = config.llm.model_copy(
            update={"provider": agent_provider or config.llm.provider, "model": agent_model or None}
        )
        config = config.model_copy(update={"llm": llm_config})
    report = SuiteReport(
        suite=suite.suite,
        agent=agent_label,
        model=f"{config.llm.provider}:{config.llm.model or llm.default_model(config.llm.provider)}",
    )
    scenarios = [s for s in suite.scenarios if not only or s.id in only]
    gate = asyncio.Semaphore(concurrency)
    transport = DemoToolsTransport()

    async def one(scenario: Scenario, run: int) -> None:
        async with gate:
            result = await run_scenario(
                config,
                scenario,
                run,
                max_turns=suite.max_turns,
                chat_fn=chat_fn,
                caller_provider=caller_provider,
                caller_model=caller_model,
                transport=transport,
            )
        report.runs.append(result)
        if on_result:
            on_result(result)

    try:
        await asyncio.gather(*(one(s, r) for s in scenarios for r in range(1, (runs or suite.runs) + 1)))
    finally:
        await transport.aclose()
    report.runs.sort(key=lambda r: ([s.id for s in scenarios].index(r.scenario), r.run))
    return report
