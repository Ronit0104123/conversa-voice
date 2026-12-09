"""
Write a dataset from reviewed calls to a folder (no size limit, unlike the
Studio's zip download).

    uv run python -m scripts.export_dataset smart-turn --out data/datasets/smart-turn
    uv run python -m scripts.export_dataset smart-turn --out ... --auto --agent cod-confirm
    uv run python -m scripts.export_dataset asr --out data/datasets/asr

Reads MongoDB and the recordings directory from the usual config (.env).
"""
from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path

import app.config  # noqa: F401  (loads .env)
from app.core.store import CallRepo, close_db, init_db
from app.quality.dataset import dir_sink, endpoint_examples, transcript_examples, write_asr, write_smart_turn


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("kind", choices=["smart-turn", "asr"])
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--agent", help="only this agent's calls")
    parser.add_argument("--auto", action="store_true", help="smart-turn: add decisions the calls confirmed")
    parser.add_argument("--limit", type=int, default=100_000, help="newest calls to read")
    args = parser.parse_args()

    await init_db()
    try:
        labelled_only = not (args.kind == "smart-turn" and args.auto)
        calls = await CallRepo.recorded_rows(args.agent, limit=args.limit, labelled_only=labelled_only)
    finally:
        await close_db()

    sink = dir_sink(args.out)
    if args.kind == "smart-turn":
        result = write_smart_turn((ex for c in calls for ex in endpoint_examples(c, args.auto)), sink)
    else:
        result = write_asr((ex for c in calls for ex in transcript_examples(c)), sink)
    print(json.dumps({"calls_read": len(calls), "out": str(args.out), **result}, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
