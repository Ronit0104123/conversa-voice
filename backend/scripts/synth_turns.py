"""
Write a synthetic Hinglish Smart Turn dataset (app/quality/synth_turns.py).

    uv run python -m scripts.synth_turns --out data/datasets/synth-hi --lines 320

Needs OPENAI_API_KEY (the lines) and AZURE_SPEECH_KEY (the voices). The
lines and Azure's audio are kept next to --out (<out>.cache), so a second
run only pays for what's missing. Azure's free tier allows 20 requests a
minute: 320 lines take about 17 minutes and a few per cent of its free
monthly characters.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import math
from pathlib import Path
from typing import Iterator, List

import httpx

import app.config  # noqa: F401  (loads .env)
from app.agents.catalog import voice_ids
from app.evals.voice.speech import azure_ssml
from app.llm import chat
from app.quality import synth_turns as st

REQUEST_GAP_SECS = 3.1  # Azure F0: 20 requests a minute


async def write_lines(count: int) -> List[str]:
    per = math.ceil(count / len(st.SCENARIOS))
    lines: List[str] = []
    for scenario in st.SCENARIOS:
        result = await chat([{"role": "user", "content": st.PROMPT.format(n=per, scenario=scenario)}], json_mode=True, temperature=1.0, max_tokens=4000)
        got = st.clean_lines(json.loads(result.content).get("lines") or [])
        print(f"{len(got):3d} lines: {scenario}")
        lines += got
    return lines


async def check_breaks(lines: List[str], cache: Path) -> dict:
    """{line index: [unfinished?] per break}, from the LLM, cached."""
    path = cache / "checks.json"
    checks = {int(k): v for k, v in json.loads(path.read_text()).items()} if path.is_file() else {}
    todo = [(i, n, text) for i, line in enumerate(lines) if i not in checks for n, text in enumerate(st.prefixes(line))]
    print(f"Checking {len(todo)} breaks")
    answers: dict = {}
    for b in range(0, len(todo), st.CHECK_BATCH):
        batch = todo[b : b + st.CHECK_BATCH]
        result = await chat([{"role": "user", "content": st.check_prompt([t for _, _, t in batch])}], json_mode=True, temperature=0, max_tokens=2000)
        got = json.loads(result.content).get("unfinished") or []
        if len(got) != len(batch):
            raise SystemExit(f"The check returned {len(got)} answers for {len(batch)} breaks; run again.")
        for (i, n, _), ok in zip(batch, got):
            answers.setdefault(i, {})[n] = bool(ok)
    for i, by_break in answers.items():
        checks[i] = [by_break[n] for n in sorted(by_break)]
    for i in range(len(lines)):
        checks.setdefault(i, [])  # no breaks
    path.write_text(json.dumps(checks))
    return checks


async def speak_all(lines: List[str], cache: Path, seed: int) -> None:
    voices = st.assign_voices(len(lines), voice_ids(), seed)
    todo = [i for i in range(len(lines)) if not (cache / f"{i:05d}.pcm").is_file()]
    print(f"Azure: {len(todo)} of {len(lines)} lines to speak")
    async with httpx.AsyncClient(timeout=60) as client:
        for n, i in enumerate(todo, 1):
            voice, rate = voices[i]
            (cache / f"{i:05d}.pcm").write_bytes(await azure_ssml(st.ssml(lines[i], voice, rate), client))
            if n % 20 == 0:
                print(f"  {n}/{len(todo)}")
            await asyncio.sleep(REQUEST_GAP_SECS)


def rows(lines: List[str], cache: Path, seed: int, checks: dict, skipped: list) -> Iterator[dict]:
    voices = st.assign_voices(len(lines), voice_ids(), seed)
    for i, line in enumerate(lines):
        voice, rate = voices[i]
        got = st.examples(st.Spoken(i, line, voice, rate, (cache / f"{i:05d}.pcm").read_bytes()), seed, checks.get(i))
        if not got:
            skipped.append(line)
        yield from got


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--lines", type=int, default=320, help="lines to write (each gives 1-3 examples)")
    parser.add_argument("--seed", type=int, default=0)
    args = parser.parse_args()

    cache = args.out.parent / f"{args.out.name}.cache"
    cache.mkdir(parents=True, exist_ok=True)
    lines = st.read_lines(cache / "lines.json")
    if lines is None:
        lines = await write_lines(args.lines)
        (cache / "lines.json").write_text(json.dumps(lines, ensure_ascii=False, indent=1))
    checks = await check_breaks(lines, cache)
    await speak_all(lines, cache, args.seed)

    skipped: list = []
    counts = st.write(rows(lines, cache, args.seed, checks, skipped), args.out)
    breaks = sum(len(c) for c in checks.values())
    kept = sum(sum(c) for c in checks.values())
    print(json.dumps({**counts, "lines": len(lines), "skipped_lines": len(skipped), "breaks_kept": f"{kept}/{breaks}"}, indent=2))
    for line in skipped[:5]:
        print(f"  skipped (breaks not found): {line}")


if __name__ == "__main__":
    asyncio.run(main())
