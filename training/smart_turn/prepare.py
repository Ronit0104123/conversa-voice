"""
Build Smart Turn training and test sets from Conversa exports, mixed with
the public data Pipecat trained v3 on.

    python prepare.py --ours exports/cod-1 --ours exports/cod-2 --out data \
        --languages hin,eng --repeat 4

Writes Hugging Face datasets (save_to_disk, a "train" split each, which is
what pipecat-ai/smart-turn's train.py loads):

  data/conversa-train        our training calls (repeated --repeat times,
                             they are few) + public clips in --languages
  data/conversa-test         our held-out calls: the number that matters
  data/public-test           public test clips in --languages, to check
                             nothing else got worse
  data/stats.json            what went where

Our examples are split by call (the same rule as the backend's benchmark,
backend/app/quality/turn_bench.py), so a caller's voice is never on both
sides. Audio isn't decoded or re-encoded here: the FLAC bytes are copied as
they are and only typed as audio at the end (an Arrow cast), so this runs
without torch.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Iterable, List, Optional, Tuple

from datasets import Audio, Dataset, DatasetDict, Features, Value, concatenate_datasets, load_dataset

PUBLIC_TRAIN = "pipecat-ai/smart-turn-data-v3.2-train"
PUBLIC_TEST = "pipecat-ai/smart-turn-data-v3.2-test"
TEST_SHARE = 0.2
COLUMNS = ["audio", "endpoint_bool", "language", "dataset"]
# Audio as plain {bytes, path} until the end: building an Audio column row by
# row makes `datasets` import torchcodec to encode it.
RAW = Features(
    {
        "audio": {"bytes": Value("binary"), "path": Value("string")},
        "endpoint_bool": Value("bool"),
        "language": Value("string"),
        "dataset": Value("string"),
    }
)


def held_out(call_id: str, share: float = TEST_SHARE) -> bool:
    """Same rule as backend/app/quality/turn_bench.py."""
    return int(hashlib.sha1(call_id.encode()).hexdigest()[:8], 16) % 1000 < share * 1000


def load_ours(folders: Iterable[str]) -> Dataset:
    """Conversa Smart Turn exports (audiofolders: metadata.jsonl + audio/*.flac)
    as one dataset, with a call_id column for the split."""
    rows = {c: [] for c in [*COLUMNS, "call_id"]}
    for folder in map(Path, folders):
        for line in (folder / "metadata.jsonl").read_text().splitlines():
            if not line.strip():
                continue
            meta = json.loads(line)
            rows["audio"].append({"bytes": (folder / meta["file_name"]).read_bytes(), "path": Path(meta["file_name"]).name})
            rows["endpoint_bool"].append(bool(meta["endpoint_bool"]))
            rows["language"].append(meta.get("language") or "hin")
            rows["dataset"].append(f"conversa-{meta.get('source') or 'review'}")
            rows["call_id"].append(meta.get("call_id") or meta["file_name"])
    return Dataset.from_dict(rows, features=Features({**RAW, "call_id": Value("string")}))


def split_by_call(ds: Dataset, share: float = TEST_SHARE) -> Tuple[Dataset, Dataset]:
    test_mask = [held_out(c, share) for c in ds["call_id"]]
    test = ds.select([i for i, t in enumerate(test_mask) if t])
    train = ds.select([i for i, t in enumerate(test_mask) if not t])
    return train.remove_columns("call_id"), test.remove_columns("call_id")


def load_public(name: str, languages: List[str], limit: Optional[int] = None) -> Dataset:
    """Public clips in these languages, streamed (the train set is 41 GB) and
    kept undecoded."""
    stream = load_dataset(name, split="train", streaming=True)
    stream = stream.select_columns(COLUMNS).cast_column("audio", Audio(decode=False))
    stream = stream.filter(lambda row: row["language"] in languages)
    if limit:
        stream = stream.take(limit)

    def rows():
        for row in stream:
            audio = row["audio"]
            yield {**row, "audio": {"bytes": audio["bytes"], "path": audio.get("path")}}

    return Dataset.from_generator(rows, features=RAW)


def as_audio(ds: Dataset) -> Dataset:
    """Type the raw bytes as 16 kHz audio (no re-encoding)."""
    return ds.cast_column("audio", Audio(sampling_rate=16000))


def mix(ours: Dataset, public: Optional[Dataset], repeat: int) -> Dataset:
    parts = [ours] * max(repeat, 1)
    if public is not None and len(public):
        parts.append(public)
    return as_audio(concatenate_datasets(parts).shuffle(seed=42))


def _counts(ds: Dataset) -> dict:
    done = sum(ds["endpoint_bool"])
    return {"examples": len(ds), "complete": done, "incomplete": len(ds) - done, "by_dataset": dict(sorted(_tally(ds["dataset"]).items()))}


def _tally(values: Iterable[str]) -> dict:
    out: dict = {}
    for v in values:
        out[v] = out.get(v, 0) + 1
    return out


def run(
    ours: List[str],
    out: Path,
    languages: List[str],
    public_limit: int = 0,
    public_test_limit: int = 0,
    repeat: int = 4,
    test_share: float = TEST_SHARE,
) -> dict:
    """Write conversa-train, conversa-test (and public-test) under `out`."""
    ours_train, ours_test = split_by_call(load_ours(ours), test_share)
    public_train = load_public(PUBLIC_TRAIN, languages, public_limit or None) if languages else None
    public_test = load_public(PUBLIC_TEST, languages, public_test_limit or None) if languages else None

    train = mix(ours_train, public_train, repeat)
    out.mkdir(parents=True, exist_ok=True)
    DatasetDict({"train": train}).save_to_disk(str(out / "conversa-train"))
    DatasetDict({"train": as_audio(ours_test)}).save_to_disk(str(out / "conversa-test"))
    stats = {"languages": languages, "repeat": repeat, "train": _counts(train), "conversa_test": _counts(ours_test)}
    if public_test is not None:
        DatasetDict({"train": as_audio(public_test)}).save_to_disk(str(out / "public-test"))
        stats["public_test"] = _counts(public_test)
    (out / "stats.json").write_text(json.dumps(stats, indent=2))
    return stats


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--ours", action="append", required=True, help="a Conversa Smart Turn export folder (repeatable)")
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--languages", default="hin,eng", help="public data to keep, ISO 639-3 (empty: none)")
    parser.add_argument("--public-limit", type=int, default=0, help="cap on public training clips (0: all that match)")
    parser.add_argument("--public-test-limit", type=int, default=0)
    parser.add_argument("--repeat", type=int, default=4, help="times our training examples appear")
    parser.add_argument("--test-share", type=float, default=TEST_SHARE)
    args = parser.parse_args()

    languages = [x.strip() for x in args.languages.split(",") if x.strip()]
    stats = run(args.ours, args.out, languages, args.public_limit, args.public_test_limit, args.repeat, args.test_share)
    print(json.dumps(stats, indent=2))


if __name__ == "__main__":
    main()
