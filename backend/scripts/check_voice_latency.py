"""Check one complete voice sweep, including runs split across CLI reports.

python -m scripts.check_voice_latency evals/stress/cod.yaml data/evals/cod_stress-<timestamp>.json
"""
from __future__ import annotations

import argparse
import json
import math
import statistics
from pathlib import Path

from app.evals.runner import RunResult, SuiteReport
from app.evals.scenarios import Suite, load_suite


def combine(suite: Suite, reports: list[dict]) -> SuiteReport:
    """Reject incomplete sweeps, duplicate attempts and mixed agent versions."""
    if not reports:
        raise ValueError("No reports supplied")
    merged = SuiteReport(suite.suite, reports[0]["agent"], reports[0]["model"])
    missing = {s.id for s in suite.scenarios}
    seen = set()
    for report in reports:
        if (report["suite"], report["agent"], report["model"]) != (merged.suite, merged.agent, merged.model):
            raise ValueError("Reports must use the same suite, agent version and model")
        for item in report["runs"]:
            run = RunResult(**item)
            if run.scenario not in missing or run.run != 1:
                raise ValueError(f"Unexpected scenario or repeat attempt for {run.scenario}")
            if not isinstance(run.call_id, str) or not run.call_id or run.call_id in seen:
                raise ValueError(f"Missing or duplicate voice call for {run.scenario}")
            if not run.agent_latencies_ms or not all(
                type(t) in (int, float) and math.isfinite(t) and t > 0 for t in run.agent_latencies_ms
            ):
                raise ValueError(f"Missing or invalid reply timings for {run.scenario}")
            if run.passed is not True or run.error or not run.checks or not all(c["passed"] is True for c in run.checks):
                run.passed = False
            merged.runs.append(run)
            missing.remove(run.scenario)
            seen.add(run.call_id)
    if missing:
        raise ValueError(f"Missing scenarios {sorted(missing)}")
    return merged


def meets_target(report: SuiteReport, target_ms: float, *, require_line: bool = False) -> bool:
    if require_line:
        if not report.runs or not all(r.line_gaps_ms for r in report.runs):
            return False
        gaps = [gap for r in report.runs for gap in r.line_gaps_ms]
        if any(type(gap) not in (float, int) or not math.isfinite(gap) or gap <= 0 for gap in gaps):
            return False
        if statistics.median(gaps) >= target_ms:
            return False
    median = report.latency()["p50_ms"]
    return report.pass_rate() == 1 and median is not None and median < target_ms


def recording_gaps(path: Path, floor: int = 300) -> list[int]:
    """Approximate audible pauses in synthetic, agent-first stereo calls.

    Independent of live VAD. The first agent phrase is the greeting. Subsequent
    phrases count once per intervening caller utterance, even for a very short
    answer. This does not measure interruption quality or distinguish fillers.
    """
    import numpy as np
    import soundfile as sf

    audio, rate = sf.read(path, dtype="int16", always_2d=True)
    if audio.shape[1] != 2:
        raise ValueError(f"Expected stereo audio in {path}")

    def spans(channel):
        indices = np.flatnonzero(np.abs(channel.astype("int32")) >= floor)
        breaks = np.flatnonzero(np.diff(indices) > rate * 0.25) + 1
        return [(p[0], p[-1]) for p in np.split(indices, breaks) if len(p) > rate * 0.002]

    caller, agent = map(spans, audio.T)
    gaps = []
    for (previous, _), (start, _) in zip(agent, agent[1:]):
        ends = [end for _, end in caller if previous < end <= start]
        if ends:
            gaps.append(round(1000 * (start - ends[-1]) / rate))
    return gaps


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("suite", type=Path)
    parser.add_argument("reports", nargs="+", type=Path)
    parser.add_argument("--target-ms", type=float, default=1300)
    parser.add_argument("--require-line", action="store_true",
                        help="Also require a measured audible reply to every expected caller line and a median below target")
    parser.add_argument("--recordings", type=Path, help="Also estimate audible gaps from agent-first stereo FLACs")
    args = parser.parse_args()
    try:
        report = combine(load_suite(args.suite), [json.loads(p.read_text()) for p in args.reports])
    except (KeyError, TypeError, ValueError, OSError) as exc:
        parser.error(str(exc))
    values = [t for r in report.runs for t in r.agent_latencies_ms]
    failed = [r.scenario for r in report.runs if not r.passed]
    stats = report.latency()
    print(f"{len(report.runs) - len(failed)}/{len(report.runs)} calls passed, {len(values)} replies, "
          f"p50 {stats['p50_ms']} ms, p95 {stats['p95_ms']} ms, max {max(values)} ms")
    if failed:
        print("Failed scenarios", ", ".join(failed))
    if all(r.line_gaps_ms for r in report.runs):
        lines = [gap for r in report.runs for gap in r.line_gaps_ms]
        audible = sorted(gap for gap in lines if gap is not None)
        if audible:
            print(f"Simulated line, {len(audible)}/{len(lines)} caller lines with audible replies, "
                  f"median {statistics.median(audible):.1f} ms, p95 {audible[math.ceil(0.95 * len(audible)) - 1]} ms "
                  f"(includes fillers)")
    if args.recordings:
        gaps = []
        for run in report.runs:
            if Path(run.call_id).name != run.call_id:
                parser.error("Invalid call ID")
            try:
                measured = recording_gaps(args.recordings / f"{run.call_id}.flac")
            except (RuntimeError, ValueError, OSError) as exc:
                parser.error(str(exc))
            if not measured:
                parser.error(f"No audible response gaps for {run.scenario}")
            gaps.extend(measured)
        print(f"Stereo estimate from {len(gaps)} gaps, median {statistics.median(gaps)} ms "
              f"(diagnostic only, includes fillers)")
    return 0 if meets_target(report, args.target_ms, require_line=args.require_line) else 1


if __name__ == "__main__":
    raise SystemExit(main())
