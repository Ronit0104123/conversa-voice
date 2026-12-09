"""
Compare Smart Turn models on a Smart Turn dataset export (Review page
download, or scripts/export_dataset.py).

    uv run python -m scripts.benchmark_smart_turn data/datasets/smart-turn
    uv run python -m scripts.benchmark_smart_turn DIR --model "" --model conversa-hi-1 --split test

--model takes a name from smart_turn.models_dir, a path to an .onnx file,
or "" for the bundled v3.2 (the default compares the bundled model with
every model in the models dir). --split test scores only the held-out calls
(the ones training/smart_turn/prepare.py keeps out of training).
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import app.config  # noqa: F401  (loads .env)
from app.agents.turn_models import available
from app.quality.turn_bench import THRESHOLD, compare, load_examples, table


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("data", type=Path, help="audiofolder with metadata.jsonl")
    parser.add_argument("--model", action="append", help="repeatable; default: bundled + all in models dir")
    parser.add_argument("--split", choices=["all", "test", "train"], default="all")
    parser.add_argument("--threshold", type=float, default=THRESHOLD)
    parser.add_argument("--json", action="store_true", help="print JSON instead of a table")
    args = parser.parse_args()

    examples = load_examples(args.data, args.split)
    if not examples:
        raise SystemExit(f"No examples in {args.data} (split {args.split})")
    models = args.model if args.model is not None else [m["name"] for m in available()]
    results = compare(models, examples, args.threshold)
    print(json.dumps(results, indent=2) if args.json else table(results))


if __name__ == "__main__":
    main()
