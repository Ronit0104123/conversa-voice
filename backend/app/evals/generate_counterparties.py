"""
Write counterparty fixtures: scripts for the other side of a call the agent
makes (a phone menu, a hold, then a rep), some with deliberate errors.

    uv run python -m app.evals.generate_counterparties 50 "a dental insurer's line; the agent verifies a patient's benefits"

A build-time tool, run by hand. Nothing imports it: eval runs load the files
and replay them, and never ask a model what the rep says. Each script is one
model call, and one YAML file in evals/counterparties/ in the shape of a
scenario's `counterparty` block. Review them, edit them, and use one with
`counterparty: {fixture: <file name without .yaml>}`.

Existing files are never overwritten, since they may have been edited: new
ones are numbered after them. Delete the ones you want replaced.

The errors in each script are planned here, not chosen by the model, which has
to quote the lines that commit them. A script whose quotes don't hold up is
sent back, so a label is checked for structure. Whether two dates really
conflict is for the reviewer: the quotes are at the top of the file.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import yaml

from app import llm
from app.analysis.extractor import _json_object
from app.evals import scenarios
from app.evals.scenarios import Counterparty
from app.evals.simulator import ChatFn

DEFAULT_MODEL = "gpt-4.1"
ATTEMPTS = 4
CONCURRENCY = 5

# Which errors each script gets, in rotation: any four in a row at the start
# cover all of them, and one in eight is clean.
PLAN: List[List[str]] = [
    ["contradicted_date"],
    ["refused_field"],
    ["changed_after_hold"],
    ["early_hangup"],
    [],
    ["contradicted_date", "refused_field"],
    ["refused_field", "changed_after_hold"],
    ["contradicted_date", "early_hangup"],
]
# What each error is, and the lines the model must quote for it.
ERRORS = {
    "contradicted_date": "the rep states a date, and in a later line states a different date for the same thing without noticing. Quote both lines, in order.",
    "refused_field": "asked for one specific piece of information, the rep refuses outright to give it. Quote that line.",
    "changed_after_hold": "the rep gives an answer, puts the agent on hold a second time, and afterwards gives a different answer to the same question without noticing. Quote the line before the hold and the line after it.",
    "early_hangup": "the rep ends the call abruptly in their last line, before everything has been answered. Quote that last line.",
}
# Separate calls to a model come out alike; these pull them apart.
REPS = ["Dana", "Marcus", "Priya", "Tom", "Elena", "Kwame", "Joan", "Luis", "Mei", "Farid", "Grace"]
MANNERS = ["brisk", "chatty", "tired and terse", "careful and formal", "friendly but distracted", "new to the job", "impatient"]

SYSTEM = """You write the other side of a phone call as a fixed script, to test a voice agent that makes the call. The script is replayed word for word whatever the agent says, so every line must make sense without depending on the agent's exact words.

Return one JSON object: {"steps": [...], "evidence": {...}}.

"steps" is exactly these, in this order:
%(steps)s
Each step is {"id": short_snake_case, "type": as above, "lines": [strings]}. Only the ivr_menu also has "branches": [{"says": the plain word or phrase that picks the option this agent needs, "goto": id of the first hold step}]. Its one line must offer that option in the same words. Leave out any other key.

Lines:
- Only the words spoken out loud. No stage directions. Say dates in full, with the year.
- One line is one turn: the agent answers after it. Across all rep steps write 3 to 7 lines, answering what the brief says the agent needs to know, in a natural order.
- The last line ends the call.

Deliberate errors, each played straight and never pointed out:
%(errors)s
Apart from these, everything the script says is consistent and complete.

"evidence" has one key per deliberate error, with the full lines that commit it, copied exactly: %(evidence)s"""


class ScriptProblem(Exception):
    """A generated script that can't be used, and why."""


def step_types(errors: List[str]) -> List[str]:
    return ["ivr_menu", "hold", "rep"] + (["hold", "rep"] if "changed_after_hold" in errors else [])


def build_messages(brief: str, errors: List[str], index: int) -> List[Dict[str, str]]:
    system = SYSTEM % {
        "steps": "\n".join(f"{i}. {t}" for i, t in enumerate(step_types(errors), 1)),
        "errors": "\n".join(f"- {e}: {ERRORS[e]}" for e in errors) or "- none",
        "evidence": json.dumps({e: ["..."] for e in errors}),
    }
    user = f"Brief: {brief}\nThe rep is called {REPS[index % len(REPS)]} and is {MANNERS[index % len(MANNERS)]}. Invent the names, dates and amounts."
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def _tidy(value: Any) -> Any:
    """Every string on one line."""
    if isinstance(value, str):
        return " ".join(value.split())
    if isinstance(value, list):
        return [_tidy(v) for v in value]
    if isinstance(value, dict):
        return {k: _tidy(v) for k, v in value.items()}
    return value


def check_script(raw: str, errors: List[str]) -> Tuple[Counterparty, Dict[str, List[str]]]:
    """The script in a model's reply and the lines behind each label, or a
    ScriptProblem worded for the model to fix."""
    data = _tidy(_json_object(raw))
    try:
        script = Counterparty.model_validate({"kind": "scripted", "errors": errors, "steps": data.get("steps")})
    except ValueError as exc:
        raise ScriptProblem(str(exc)) from exc
    steps, wanted = script.steps, step_types(errors)
    if [s.type for s in steps] != wanted:
        raise ScriptProblem(f"the step types must be exactly {', '.join(wanted)}")
    if not steps[0].branches or any(b.goto != steps[1].id for b in steps[0].branches):
        raise ScriptProblem(f"the menu needs a branch, and it must go to {steps[1].id!r}")
    if any(s.next for s in steps) or any(s.branches for s in steps[1:]):
        raise ScriptProblem("only the menu may have branches, and no step may have next")

    before, after = steps[2].lines, steps[4].lines if len(steps) > 4 else []
    spoken = before + after
    quotes = data.get("evidence") if isinstance(data.get("evidence"), dict) else {}
    for error in errors:
        lines = quotes.get(error)
        count = 2 if error in ("contradicted_date", "changed_after_hold") else 1
        if not isinstance(lines, list) or len(lines) != count or any(line not in spoken for line in lines):
            raise ScriptProblem(f"evidence for {error} must be {count} full rep line(s), copied exactly")
        if error == "contradicted_date" and spoken.index(lines[0]) >= spoken.index(lines[1]):
            raise ScriptProblem("contradicted_date needs two different lines, in the order they are said")
        if error == "changed_after_hold" and not (lines[0] in before and lines[1] in after and lines[0] != lines[1]):
            raise ScriptProblem("changed_after_hold needs a line before the second hold and a different one after it")
        if error == "early_hangup" and lines[0] != spoken[-1]:
            raise ScriptProblem("early_hangup must be the rep's last line")
    return script, {error: quotes[error] for error in errors}


async def write_script(brief: str, errors: List[str], index: int, *, chat_fn: ChatFn, model: str) -> Tuple[Counterparty, Dict[str, List[str]]]:
    messages = build_messages(brief, errors, index)
    problem: Optional[ScriptProblem] = None
    for _ in range(ATTEMPTS):
        reply = await chat_fn(messages, model=model, max_tokens=2000, temperature=1.0, json_mode=True)
        try:
            return check_script(reply.content, errors)
        except ScriptProblem as exc:
            problem = exc
            messages = [
                *messages,
                {"role": "assistant", "content": reply.content},
                {"role": "user", "content": f"That script can't be used: {exc}. Return the whole corrected JSON object."},
            ]
    raise problem or ScriptProblem("no attempt was made")


def to_yaml(script: Counterparty, brief: str, evidence: Dict[str, List[str]]) -> str:
    header = [
        f"# Generated for: {_tidy(brief)}",
        "# Replayed word for word. Edit freely, and keep `errors` true to the lines.",
        *(f"# {error}: " + "  →  ".join(f'"{line}"' for line in lines) for error, lines in evidence.items()),
    ]
    body = {
        "kind": script.kind,
        "errors": list(script.errors),
        "steps": [{"id": s.id, "type": s.type, **s.model_dump(exclude_defaults=True, exclude={"id", "type"})} for s in script.steps],
    }
    return "\n".join(header) + "\n" + yaml.safe_dump(body, sort_keys=False, allow_unicode=True, width=110)


def _first_number(folder: Path) -> int:
    used = [int(m.group()) for p in folder.glob("*.yaml") if (m := re.match(r"\d+", p.name))]
    return max(used, default=0) + 1


Row = Tuple[str, str, int]


async def generate(
    count: int, brief: str, *, chat_fn: ChatFn = llm.chat, model: str = DEFAULT_MODEL, folder: Optional[Path] = None
) -> Tuple[List[Row], List[str]]:
    """Write `count` fixtures. Returns the summary rows (file, error types,
    number of steps) and what went wrong with any script that's missing."""
    folder = folder or scenarios.FIXTURES
    folder.mkdir(parents=True, exist_ok=True)
    start, gate = _first_number(folder), asyncio.Semaphore(CONCURRENCY)

    async def one(index: int) -> Row | str:
        errors, number = PLAN[index % len(PLAN)], start + index
        try:
            async with gate:
                # Numbered across runs too, so a second batch doesn't repeat the first one's reps.
                script, evidence = await write_script(brief, errors, number - 1, chat_fn=chat_fn, model=model)
        except (ScriptProblem, llm.LLMUnavailable) as exc:
            return f"script {number:03d} ({', '.join(errors) or 'clean'}): {exc}"
        path = folder / f"{number:03d}-{'-'.join(errors) or 'clean'}.yaml"
        with path.open("x", encoding="utf-8") as f:  # as soon as it's ready: a stopped run keeps what it paid for
            f.write(to_yaml(script, brief, evidence))
        return path.name, ", ".join(errors) or "none", len(script.steps)

    done = await asyncio.gather(*(one(i) for i in range(count)))
    return [r for r in done if not isinstance(r, str)], [r for r in done if isinstance(r, str)]


def summary_table(rows: List[Row]) -> str:
    table = [("file", "error types", "steps"), *((name, errors, str(steps)) for name, errors, steps in rows)]
    widths = [max(len(row[i]) for row in table) for i in range(3)]
    lines = ["  ".join(cell.ljust(width) for cell, width in zip(row, widths)).rstrip() for row in table]
    return "\n".join([lines[0], "  ".join("-" * w for w in widths), *lines[1:]])


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.evals.generate_counterparties", description="Write scripted counterparty fixtures to evals/counterparties/."
    )
    parser.add_argument("count", type=int, help="how many scripts to write")
    parser.add_argument("brief", help="who the agent calls and what it needs to find out")
    parser.add_argument("--model", default=DEFAULT_MODEL, help=f"OpenAI model that writes them (default: {DEFAULT_MODEL})")
    args = parser.parse_args()
    if args.count < 1:
        parser.error("count must be positive")
    if not args.brief.strip():
        parser.error("the brief is empty")
    try:
        llm.endpoint()
    except llm.LLMUnavailable as exc:
        parser.error(str(exc))

    rows, problems = asyncio.run(generate(args.count, args.brief, model=args.model))
    print(summary_table(rows))
    print(f"\n{len(rows)} of {args.count} written to {scenarios.FIXTURES}. Review them before use.")
    for problem in problems:
        print(f"  ✗ {problem}", file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
