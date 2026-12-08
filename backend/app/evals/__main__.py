"""
Run an eval suite from the command line.

    uv run python -m app.evals evals/cod_confirmation.yaml
    uv run python -m app.evals evals/cod_confirmation.yaml --runs 5 --only confirms cancels
    uv run python -m app.evals evals/lead_qualification.yaml --min-pass-rate 0.8   # for CI
    uv run python -m app.evals evals/cod_confirmation.yaml --agent-provider groq   # compare models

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
from app.evals.runner import RunResult, run_suite
from app.evals.scenarios import load_suite

REPORT_DIR = BACKEND_DIR / "data" / "evals"


def _print_run(result: RunResult) -> None:
    mark = "PASS" if result.passed else "FAIL"
    print(f"  {mark}  {result.scenario} #{result.run}  ({result.agent_turns} turns, {result.ended_by}, {result.seconds}s)")
    for check in result.checks:
        if not check["passed"]:
            print(f"        ✗ {check['name']}: {check['detail']}")
    if result.error:
        print(f"        ✗ error: {result.error}")


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m app.evals", description="Simulated-caller evals for an agent.")
    parser.add_argument("suite", type=Path)
    parser.add_argument("--runs", type=int, help="runs per scenario (default: the suite's)")
    parser.add_argument("--only", nargs="+", help="scenario ids to run")
    parser.add_argument("--concurrency", type=int, default=3)
    parser.add_argument("--agent-provider", help="run the agent on this LLM provider instead of its own")
    parser.add_argument("--agent-model", help="with --agent-provider: the model (default: the provider's)")
    parser.add_argument("--caller-provider", help="LLM provider for the simulated caller (default: the agent's)")
    parser.add_argument("--caller-model")
    parser.add_argument("--min-pass-rate", type=float, default=0.0, help="exit 1 below this pass rate (0–1)")
    args = parser.parse_args()

    suite = load_suite(args.suite)
    print(f"{suite.suite}: {len(suite.scenarios)} scenarios × {args.runs or suite.runs} runs")
    report = asyncio.run(
        run_suite(
            suite,
            runs=args.runs,
            only=args.only,
            concurrency=args.concurrency,
            caller_provider=args.caller_provider,
            caller_model=args.caller_model,
            agent_provider=args.agent_provider,
            agent_model=args.agent_model,
            on_result=_print_run,
        )
    )

    summary = report.to_dict()
    print(f"\n{report.agent} on {report.model}")
    for name, s in summary["scenarios"].items():
        print(f"  {name:<28} {s['passed']}/{s['runs']} passed   avg {s['avg_agent_turns']} agent turns")
    latency = summary["llm_latency"]
    print(f"Pass rate {summary['pass_rate']:.0%}   LLM response p50 {latency['p50_ms']} ms, p95 {latency['p95_ms']} ms")

    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    path = REPORT_DIR / f"{suite.suite}-{datetime.now().strftime('%Y%m%d-%H%M%S')}.json"
    path.write_text(json.dumps(summary, indent=2, ensure_ascii=False, default=str))
    print(f"Report: {path.relative_to(BACKEND_DIR)}")
    return 0 if report.pass_rate() >= args.min_pass_rate else 1


if __name__ == "__main__":
    sys.exit(main())
