"""
Run an eval suite from the command line.

    uv run python -m app.evals evals/cod_confirmation.yaml
    uv run python -m app.evals evals/cod_confirmation.yaml --runs 5 --only confirms cancels_with_reason
    uv run python -m app.evals evals/lead_qualification.yaml --min-pass-rate 0.8   # for CI
    uv run python -m app.evals evals/outbound/benefits_verification.yaml   # scripted IVR and rep, rubric judge
    uv run python -m app.evals evals/stress/cod.yaml --voice   # real-time voice calls to a saved agent

Prints one line per run and a summary, and writes the full report (every
transcript, tool call and check) to data/evals/.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import datetime
from pathlib import Path

from app.config import BACKEND_DIR
from app.evals.judge import RUBRIC_CHECK
from app.evals.runner import RunResult, SuiteReport, pick, run_suite
from app.evals.scenarios import Suite, load_suite, require_voice_support

REPORT_DIR = BACKEND_DIR / "data" / "evals"


def _print_run(result: RunResult) -> None:
    mark = "PASS" if result.passed else "FAIL"
    print(f"  {mark}  {result.scenario} #{result.run}  ({result.agent_turns} turns, {result.ended_by}, {result.seconds}s)")
    for check in result.checks:
        if not check["passed"] and not check["name"].startswith(RUBRIC_CHECK):
            print(f"        ✗ {check['name']}: {check['detail']}")
    for item in result.rubric:
        print(f"        {item['verdict']:<12}  {item['item']}: {item['reason']}")
    if result.error:
        print(f"        ✗ error: {result.error}")


async def _run_voice(suite: Suite, args: argparse.Namespace) -> SuiteReport:
    """Voice calls through the agent's real pipeline: needs the database and
    the live speech providers, like the server."""
    from app.agents.repo import AgentRepo
    from app.core.store import init_db
    from app.evals.voice.scripted import run_scripted_suite

    agent_id = args.agent or suite.agent_id
    if not agent_id:
        raise SystemExit("--voice needs a saved agent: agent_id in the suite, or --agent")
    await init_db()
    agent = await AgentRepo.get(agent_id)
    if agent is None:
        raise SystemExit(f"No agent {agent_id!r}")
    return await run_scripted_suite(
        agent, suite, runs=args.runs or suite.runs, only=args.only, caller_model=args.caller_model, on_result=_print_run
    )


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m app.evals", description="Simulated-caller evals for an agent.")
    parser.add_argument("suite", type=Path)
    parser.add_argument("--runs", type=int, help="runs per scenario (default: the suite's)")
    parser.add_argument("--only", nargs="+", help="scenario ids to run")
    parser.add_argument("--concurrency", type=int, default=3)
    parser.add_argument("--caller-model", help="OpenAI model for the simulated caller (default: the agent's)")
    parser.add_argument("--min-pass-rate", type=float, default=0.0, help="exit 1 below this pass rate (0–1)")
    parser.add_argument("--voice", action="store_true", help="run as real-time voice calls (scripted callers, health checks)")
    parser.add_argument("--agent", help="--voice: the saved agent to call (default: the suite's agent_id)")
    args = parser.parse_args()

    suite = load_suite(args.suite)
    if args.runs is not None and args.runs < 1:
        parser.error("--runs must be positive")
    if args.concurrency < 1:
        parser.error("--concurrency must be positive")
    if not 0 <= args.min_pass_rate <= 1:
        parser.error("--min-pass-rate must be between 0 and 1")
    if args.agent and not args.voice:
        parser.error("--agent requires --voice, or use agent_id in the suite for text runs")
    if args.only:
        unknown = set(args.only) - {s.id for s in suite.scenarios}
        if unknown:
            parser.error(f"Unknown scenarios: {', '.join(sorted(unknown))}")
    if args.voice:
        try:
            require_voice_support(pick(suite, args.only))
        except ValueError as exc:
            parser.error(str(exc))
    count = len(set(args.only)) if args.only else len(suite.scenarios)
    print(f"{suite.suite}: {count} scenarios × {args.runs or suite.runs} runs" + (" (voice)" if args.voice else ""))
    if args.voice:
        report = asyncio.run(_run_voice(suite, args))
    else:
        report = asyncio.run(
            run_suite(
                suite,
                runs=args.runs,
                only=args.only,
                concurrency=args.concurrency,
                caller_model=args.caller_model,
                on_result=_print_run,
            )
        )

    summary = report.to_dict()
    print(f"\n{report.agent} on {report.model}")
    for name, s in summary["scenarios"].items():
        print(f"  {name:<28} {s['passed']}/{s['runs']} passed   avg {s['avg_agent_turns']} agent turns")
    latency = summary["llm_latency"]
    metric = "Caller to agent audio" if args.voice else "LLM response"
    print(f"Pass rate {summary['pass_rate']:.0%}   {metric} p50 {latency['p50_ms']} ms, p95 {latency['p95_ms']} ms")

    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    path = REPORT_DIR / f"{suite.suite}-{datetime.now().strftime('%Y%m%d-%H%M%S')}.json"
    path.write_text(json.dumps(summary, indent=2, ensure_ascii=False, default=str))
    print(f"Report: {path.relative_to(BACKEND_DIR)}")
    if not report.runs or any(r.error for r in report.runs):
        return 1
    return 0 if report.pass_rate() >= args.min_pass_rate else 1


if __name__ == "__main__":
    sys.exit(main())
