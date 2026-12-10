"""
The prompt loop: from a test run's failures, draft a revised prompt, then
judge the draft by running the same suite on it.

    failures (a done run) → propose() → a draft prompt
    the suite on the draft → compare(baseline, candidate) → better / same / worse

A draft only ships if it passes more and no scenario got worse, so a fix
for one failure can't quietly break another. A scenario that dipped while
the draft passed more overall runs again on both prompts first, and counts
as worse only if the draft does worse again: one unlucky call shouldn't
sink a good draft. The judge is the suite, not the model that wrote the draft.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from app import llm
from app.agents.schema import AgentConfig, template_variables
from app.config import get_app_config
from app.evals.scenarios import Suite
from app.evals.simulator import ChatFn

DEFAULT_MODEL = "gpt-4.1"
MAX_FAILED_CALLS = 6
MAX_TRANSCRIPT_CHARS = 4000
MAX_PROMPT_CHARS = 20_000

INSTRUCTIONS = """You improve the system prompt of a phone agent that speaks Hinglish, so that it passes its test calls.
You get the agent's current prompt, the test calls it failed (the caller's brief, what was expected, the checks that failed, the transcript) and the scenarios it passes.

Rules:
- Find the cause behind each failure, then fix it with the smallest change to the prompt. Keep everything that already works.
- Write general instructions about behaviour. Never mention test scenarios, their ids, or the callers' names: the tests stand for real callers.
- Keep every {{variable}} placeholder exactly as written. Keep the prompt's language, structure and tone.
- The platform appends its own rules after the prompt (speech style, staying on task, the tool list, the date): don't repeat them.
- If a failure comes from the test itself or from a tool rather than the prompt, say so in the diagnosis and leave the prompt alone for it.
- A transcript line marked as a tool's own reply was spoken without the model: nothing in the prompt can change its wording. Name it in the diagnosis as a tool problem and add no rule about it.
- A "never says" check is a regex; its reason, when given, says what's wrong. Fix that behaviour. Never copy the regex's words into the prompt as banned words.
- A tool check's reason, when given, says why those arguments are needed: make the agent meet it for every caller, however they speak.

Reply with JSON only: {"diagnosis": "what went wrong and why, in 1-3 sentences", "changes": ["each change, one short line"], "system_prompt": "the full revised prompt"}"""


class ProposalError(Exception):
    """The model's draft can't be used."""


@dataclass
class Proposal:
    system_prompt: str
    diagnosis: str
    changes: List[str] = field(default_factory=list)


def model_name() -> str:
    return get_app_config().prompt_loop.get("model") or DEFAULT_MODEL


def _line(entry: Dict[str, Any]) -> str:
    if entry.get("role") == "tool":
        data = entry.get("data") or {}
        status = "ok" if data.get("ok") else f"failed: {data.get('error')}"
        return f"[tool] {data.get('tool', entry.get('text'))}({json.dumps(data.get('arguments') or {}, ensure_ascii=False)}) {status}"
    if entry.get("spoken_by"):
        return f"Agent (the {entry['spoken_by']} tool's own reply, spoken as is: the prompt can't change it): {entry.get('text', '')}"
    speaker = "Agent" if entry.get("role") == "assistant" else "Caller"
    return f"{speaker}: {entry.get('text', '')}"


def transcript_text(transcript: List[Dict[str, Any]]) -> str:
    text = "\n".join(_line(e) for e in transcript)
    return text if len(text) <= MAX_TRANSCRIPT_CHARS else text[:MAX_TRANSCRIPT_CHARS] + "\n…"


def failed_calls(report: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Failed simulated calls, one per scenario first so every failing
    scenario is seen before any is seen twice."""
    failed = [r for r in report.get("runs") or [] if not r.get("passed")]
    first: Dict[str, Dict[str, Any]] = {}
    for r in failed:
        first.setdefault(r["scenario"], r)
    rest = [r for r in failed if first.get(r["scenario"]) is not r]
    return (list(first.values()) + rest)[:MAX_FAILED_CALLS]


def brief(config: AgentConfig, suite: Suite, report: Dict[str, Any]) -> str:
    """Everything the drafting model needs, as one message."""
    scenarios = {s.id: s for s in suite.scenarios}
    parts = [f"# Current prompt\n<<<\n{config.system_prompt}\n>>>"]
    if config.knowledge.strip():
        parts.append(f"# Reference information (appended to the prompt)\n{config.knowledge.strip()}")
    tools = [f"- {t.name}: {t.description}" for t in config.tools if t.enabled]
    if tools:
        parts.append("# The agent's tools\n" + "\n".join(tools))

    failures = []
    for run in failed_calls(report):
        scenario = scenarios.get(run["scenario"])
        expected = scenario.expect.model_dump(exclude_defaults=True) if scenario else {}
        checks = "\n".join(f"- {c['name']}: {c.get('detail') or 'failed'}" for c in run.get("checks", []) if not c.get("passed"))
        failures.append(
            f"## Failed call\nCaller's brief: {scenario.caller.strip() if scenario else '?'}\n"
            f"Expected: {json.dumps(expected, ensure_ascii=False)}\nFailed checks:\n{checks or '- ' + (run.get('error') or '?')}\n"
            f"Transcript:\n{transcript_text(run.get('transcript') or [])}"
        )
    parts.append("# Test calls the agent failed\n\n" + "\n\n".join(failures))

    stats = report.get("scenarios") or {}
    passing = [s for s in suite.scenarios if s.id in stats and stats[s.id]["passed"] == stats[s.id]["runs"]]
    if passing:
        parts.append("# Scenarios it passes (keep them passing)\n" + "\n".join(f"- {s.caller.strip().splitlines()[0]}" for s in passing))
    return "\n\n".join(parts)


def check_draft(old: str, draft: Dict[str, Any]) -> Proposal:
    prompt = str(draft.get("system_prompt") or "").strip()
    if not prompt:
        raise ProposalError("The draft has no prompt.")
    if len(prompt) > MAX_PROMPT_CHARS:
        raise ProposalError("The draft prompt is too long.")
    if prompt == old.strip():
        raise ProposalError(f"No prompt change was proposed. {draft.get('diagnosis') or ''}".strip())
    lost = [v for v in template_variables(old) if v not in template_variables(prompt)]
    if lost:
        raise ProposalError(f"The draft dropped placeholders: {', '.join('{{' + v + '}}' for v in lost)}")
    changes = draft.get("changes") or []
    return Proposal(
        system_prompt=prompt,
        diagnosis=str(draft.get("diagnosis") or "").strip(),
        changes=[str(c).strip() for c in changes if str(c).strip()] if isinstance(changes, list) else [],
    )


async def propose(config: AgentConfig, suite: Suite, report: Dict[str, Any], *, chat_fn: ChatFn = llm.chat, model: Optional[str] = None) -> Proposal:
    if not failed_calls(report):
        raise ProposalError("Nothing failed in this run.")
    result = await chat_fn(
        [{"role": "system", "content": INSTRUCTIONS}, {"role": "user", "content": brief(config, suite, report)}],
        model=model or model_name(),
        json_mode=True,
        max_tokens=4000,
        temperature=0.2,
    )
    try:
        draft = json.loads(result.content)
    except ValueError as exc:
        raise ProposalError("The model didn't reply with JSON.") from exc
    if not isinstance(draft, dict):
        raise ProposalError("The model didn't reply with a JSON object.")
    return check_draft(config.system_prompt, draft)


def _rates(report: Dict[str, Any]) -> Dict[str, float]:
    return {k: v["passed"] / v["runs"] for k, v in (report.get("scenarios") or {}).items() if v.get("runs")}


def _gained(rows: List[Dict[str, Any]]) -> float:
    return sum(r["after"] - (r["before"] or 0) for r in rows)


def to_recheck(comparison: Dict[str, Any]) -> List[str]:
    """Scenarios to run again before the verdict stands: the ones that dipped
    when the draft passed more overall. With few runs, a dip is often the
    simulated caller acting differently, not the prompt; a real regression
    shows up again."""
    return list(comparison["worse"]) if comparison["verdict"] == "worse" and _gained(comparison["scenarios"]) > 0 else []


def compare(baseline: Dict[str, Any], candidate: Dict[str, Any]) -> Dict[str, Any]:
    """Per-scenario pass rates before and after, and the verdict:
    better = more passes and no scenario worse; worse = any scenario worse."""
    before, after = _rates(baseline), _rates(candidate)
    rows = [{"scenario": s, "before": before.get(s), "after": rate} for s, rate in after.items()]
    worse = [r["scenario"] for r in rows if r["before"] is not None and r["after"] < r["before"]]
    verdict = "worse" if worse else "better" if _gained(rows) > 0 else "same"
    return {
        "verdict": verdict,
        "pass_rate": {"before": baseline.get("pass_rate"), "after": candidate.get("pass_rate")},
        "scenarios": rows,
        "worse": worse,
    }


def rejudge(comparison: Dict[str, Any], again_before: Dict[str, Any], again_after: Dict[str, Any]) -> Dict[str, Any]:
    """The verdict once the scenarios that dipped ran again on both prompts:
    a dip counts only if the draft does worse again."""
    before, after = _rates(again_before), _rates(again_after)
    rechecked = {s: {"before": before.get(s), "after": after.get(s)} for s in comparison["worse"]}
    worse = [s for s, r in rechecked.items() if r["after"] is None or r["after"] < (r["before"] or 0)]
    return {**comparison, "verdict": "worse" if worse else "better", "worse": worse, "rechecked": rechecked}
