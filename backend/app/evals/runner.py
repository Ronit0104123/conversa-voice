"""Run a suite: every scenario `runs` times, then aggregate."""
from __future__ import annotations

import asyncio
import inspect
import statistics
import time
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any, Awaitable, Callable, Dict, List, Optional

import httpx

from app import llm
from app.agents.prompting import agent_date
from app.agents.schema import AgentConfig
from app.agents.templates import get_template
from app.analysis import analyze_call
from app.api.demo_tools.local import DemoToolsTransport
from app.evals.checks import Check, evaluate
from app.evals.judge import judge_rubric, rubric_checks
from app.evals.scenarios import Scenario, Suite
from app.evals.simulator import ChatFn, Simulation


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
    call_id: Optional[str] = None  # voice tests: the saved call
    line_gaps_ms: List[Optional[float]] = field(default_factory=list)  # scripted calls only
    # What a scripted counterparty really said: {turn, step, type, text}, turn = index in transcript.
    ground_truth: List[Dict[str, Any]] = field(default_factory=list)
    rubric: List[Dict[str, str]] = field(default_factory=list)  # {item, verdict, reason} per expect.rubric item


def _run_dict(run: RunResult) -> Dict[str, Any]:
    """Runs without a script or a rubric keep the report shape they always had."""
    unused = {key for key in ("ground_truth", "rubric") if not getattr(run, key)}
    return {k: v for k, v in asdict(run).items() if k not in unused}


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
            "runs": [_run_dict(r) for r in self.runs],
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
    caller_model: Optional[str] = None,
    transport: Optional[httpx.AsyncBaseTransport] = None,
) -> RunResult:
    started = time.perf_counter()
    today = agent_date(config)
    sim = Simulation(
        config,
        scenario.caller,
        variables=scenario.variables,
        max_turns=max_turns,
        chat_fn=chat_fn,
        caller_model=caller_model,
        tool_transport=transport,
        call_id=f"eval-{scenario.id}-{run}-{uuid.uuid4().hex[:8]}",  # its own demo calendar
        counterparty=scenario.counterparty,
    )
    convo = await sim.run()
    analysis = None
    if scenario.expect.analysis and not convo.error:
        analysis = await analyze_call(config, convo.transcript, sim.call["variables"])
    checks: List[Check] = evaluate(scenario.expect, convo, analysis, today=today)
    rubric: List[Dict[str, str]] = []
    if scenario.expect.rubric and not convo.error:
        rubric = await judge_rubric(
            scenario.expect.rubric, convo.transcript, convo.ground_truth, analysis=analysis, chat_fn=chat_fn
        )
        # Also as checks, so the pass rate and the prompt loop see them.
        checks += rubric_checks(rubric)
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
        ground_truth=convo.ground_truth,
        rubric=rubric,
    )


Play = Callable[[Scenario, int], Awaitable[RunResult]]


async def run_many(scenarios: List[Scenario], runs: int, play: Play, *, concurrency: int, on_result=None) -> List[RunResult]:
    """Every scenario `runs` times, `concurrency` at once, in scenario order.
    `on_result` (may be async) hears each result as it lands."""
    if runs < 1 or concurrency < 1:
        raise ValueError("runs and concurrency must be positive")
    gate = asyncio.Semaphore(concurrency)
    results: List[RunResult] = []

    async def one(scenario: Scenario, run: int) -> None:
        async with gate:
            result = await play(scenario, run)
        results.append(result)
        if on_result and inspect.isawaitable(done := on_result(result)):
            await done

    await asyncio.gather(*(one(s, r) for s in scenarios for r in range(1, runs + 1)))
    order = [s.id for s in scenarios]
    return sorted(results, key=lambda r: (order.index(r.scenario), r.run))


def pick(suite: Suite, only: Optional[List[str]]) -> List[Scenario]:
    return [s for s in suite.scenarios if not only or s.id in only]


async def run_suite(
    suite: Suite,
    *,
    runs: Optional[int] = None,
    only: Optional[List[str]] = None,
    concurrency: int = 3,
    chat_fn: ChatFn = llm.chat,
    caller_model: Optional[str] = None,
    on_result=None,
    config: Optional[AgentConfig] = None,
    agent_label: Optional[str] = None,
) -> SuiteReport:
    """Run every scenario `runs` times in text. `config` overrides the
    suite's agent, e.g. to test an unsaved prompt."""
    if config is None:
        config, agent_label = await resolve_config(suite)
    report = SuiteReport(suite=suite.suite, agent=agent_label or "", model=f"{config.llm.provider}:{config.llm.model}")
    transport = DemoToolsTransport()

    async def play(scenario: Scenario, run: int) -> RunResult:
        return await run_scenario(
            config, scenario, run, max_turns=suite.max_turns, chat_fn=chat_fn, caller_model=caller_model, transport=transport
        )

    try:
        report.runs = await run_many(pick(suite, only), suite.runs if runs is None else runs, play, concurrency=concurrency, on_result=on_result)
    finally:
        await transport.aclose()
    return report
