"""
Retrain Smart Turn on an agent's recorded calls and benchmark the result
against the model it uses now (app/quality/turn_training.py).

    uv run python -m scripts.retrain_turn_model --agent ID [--apply]

Writes the model and its report to `smart_turn.models_dir` (config/app.yaml).
--apply saves it as the agent's new version, only if it passed the gate.

Callers are told apart by phone number; a web call counts as its own caller.
The first run downloads public Smart Turn clips from Hugging Face (about 4,000,
kept as features, a few MB). Nothing about your calls is sent anywhere.

To check the method on simulated calls (never goes live):
    --agent ID --test-calls             the agent's test calls in the database
    --calls FILE --recordings DIR       a JSON list of calls: id, caller, turn_log, recording
"""
from __future__ import annotations

import argparse
import asyncio
import io
import json
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

import numpy as np

import app.config  # noqa: F401  (loads .env)
from app.agents.repo import AgentRepo
from app.agents.turn_models import NAME, models_dir, switch_refusal
from app.core.store import CallRepo, close_db, init_db
from app.quality import turn_training
from app.recording.store import recording_path

DATASET = "pipecat-ai/smart-turn-data-v3.2-"
API = "https://datasets-server.huggingface.co/filter"
# language: clips wanted from the training and the test split
PUBLIC = {"hin": (1600, 700), "eng": (1300, 600)}


def public_clips(split: str, lang: str, want: int, encode) -> List[np.ndarray]:
    """[Encoder rows, done] of public clips, spread over the split; cached."""
    cache = models_dir() / "public" / f"{split}-{lang}.npz"
    if cache.is_file():
        saved = np.load(cache)
        return [saved["x"], saved["done"]]
    import httpx
    import soundfile as sf
    import soxr

    print(f"downloading {want} public {lang} {split} clips")
    x, done = [], []
    with httpx.Client(timeout=90, follow_redirects=True) as http:

        def page(offset: int) -> Dict[str, Any]:
            params = {"dataset": DATASET + split, "config": "default", "split": "train", "where": f"\"language\"='{lang}'", "offset": offset, "length": 100}
            for _ in range(12):  # the server indexes a dataset on first use
                try:
                    body = http.get(API, params=params).json()
                    if "rows" in body:
                        return body
                except (httpx.HTTPError, ValueError):
                    pass
                time.sleep(15)
            raise SystemExit("Hugging Face isn't answering; try again later.")

        total = page(0)["num_rows_total"]
        for offset in range(0, total, max(100, total * 100 // want)):
            for row in page(offset)["rows"]:
                try:
                    audio, rate = sf.read(io.BytesIO(http.get(row["row"]["audio"][0]["src"]).content), dtype="float32", always_2d=True)
                except (httpx.HTTPError, sf.LibsndfileError):
                    continue
                mono = audio.mean(1)
                x.append(encode(mono if rate == 16000 else soxr.resample(mono, rate, 16000)))
                done.append(int(row["row"]["endpoint_bool"]))
    cache.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(cache, x=np.array(x), done=np.array(done))
    return [np.array(x), np.array(done)]


def show(report: Dict[str, Any]) -> None:
    def line(name: str, s: Dict[str, Any]) -> None:
        print(f"  {name:<10} right {s['balanced_accuracy']:.1%}   cut off {s['cut_off_rate']:.1%}   answered late {s['late_rate']:.1%}")

    unheard = report["unheard_callers"]
    print(f"\n{report['model']} against {report['compared_with']}, {report['calls']} calls")
    print(f"{unheard['callers']} callers it never heard, {unheard['calls']} calls, {unheard['new']['pauses']} pauses:")
    line("current", unheard["old"]), line("retrained", unheard["new"])
    print(f"  gain {unheard['gain']:+.1%}, 95% interval {unheard['gain_95'][0]:+.1%} to {unheard['gain_95'][1]:+.1%}")
    for caller, scores in (report.get("per_caller") or {}).items():
        print(f" {caller}:")
        line("current", scores["old"]), line("retrained", scores["new"])
    for lang, scores in report["public"].items():
        print(f"public {lang} clips, {scores['new']['pauses']}:")
        line("current", scores["old"]), line("retrained", scores["new"])
    for check, ok in report["gate"]["checks"].items():
        print(f"  {'pass' if ok else 'FAIL'}  {check}")


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--agent", help="the agent whose calls to use")
    parser.add_argument("--test-calls", action="store_true", help="use its simulated calls instead of the real ones")
    parser.add_argument("--calls", type=Path, help="a JSON file of simulated calls instead of the database")
    parser.add_argument("--recordings", type=Path, help="where the recordings of --calls are")
    parser.add_argument("--name", help="name of the new model")
    parser.add_argument("--limit", type=int, default=2000, help="newest calls to use")
    parser.add_argument("--apply", action="store_true", help="put it live if it passes")
    args = parser.parse_args()
    if bool(args.agent) == bool(args.calls) or bool(args.calls) != bool(args.recordings):
        parser.error("give --agent, or --calls with --recordings")
    simulated = bool(args.calls or args.test_calls)
    if args.apply and simulated:
        parser.error("--apply needs real calls")
    name = args.name or f"{args.agent or 'simulated'}-{datetime.now(timezone.utc):%Y%m%d-%H%M%S}"[-64:]
    out = models_dir() / f"{name}.onnx"
    if not NAME.match(name) or out.exists():
        parser.error(f"{name}: not a usable name, or already taken")

    agent = None
    try:
        if args.calls:
            calls = json.loads(args.calls.read_text())
        else:
            await init_db()
            agent = await AgentRepo.get(args.agent)
            if agent is None:
                raise SystemExit("No such agent")
            calls = await CallRepo.recorded_rows(agent.id, limit=args.limit, test_calls=args.test_calls)
        caller_of = {c["id"]: c.get("caller") or c.get("caller_number") or c["id"] for c in calls}

        def path_of(call_id: str) -> Path:
            return args.recordings / f"{call_id}.flac" if args.recordings else recording_path(call_id)

        rows = turn_training.load_audio((r for c in calls for r in turn_training.examples(c)), path_of)
        print(f"{len(rows)} labelled pauses from {len({r['call_id'] for r in rows})} calls")
        if len({caller_of[r["call_id"]] for r in rows}) <= turn_training.MIN_TEST_CALLERS:
            raise SystemExit(f"Not enough recorded calls: needs more than {turn_training.MIN_TEST_CALLERS} callers.")
        encode = turn_training.Encoder()
        train = [public_clips("train", lang, want[0], encode) for lang, want in PUBLIC.items()]
        test = {lang: public_clips("test", lang, want[1], encode) for lang, want in PUBLIC.items()}
        current = agent.config.turn_taking.smart_turn_model if agent else ""
        report = turn_training.retrain(
            rows, caller_of, [np.concatenate(part) for part in zip(*train)], test, out, current,
            calls="simulated" if simulated else "real", agent_id=agent.id if agent else None, progress=print,
        )
        show(report)
        print(f"\n{'Passed' if report['gate']['passed'] else 'Did not pass'}. Report: {out.with_suffix('.json')}")
        if args.apply:
            why = switch_refusal(name, current, agent.id)
            latest = await AgentRepo.get(agent.id)
            if why or latest is None or latest.version != agent.version:
                raise SystemExit(f"Not applied: {why or 'the agent changed meanwhile'}.")
            config = agent.config.model_copy(deep=True)
            config.turn_taking.smart_turn_model = name
            updated = await AgentRepo.update(agent.id, config=config)
            print(f"Live as v{updated.version}.")
    finally:
        await close_db()


if __name__ == "__main__":
    asyncio.run(main())
