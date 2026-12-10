"""Score one simulated call against its scenario's expectations."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from app.evals.scenarios import Expectation, ToolExpectation
from app.evals.simulator import Conversation, ToolCall


@dataclass
class Check:
    name: str
    passed: bool
    detail: str = ""


def _same(expected: Any, actual: Any) -> bool:
    if isinstance(expected, str) and isinstance(actual, str):
        return expected.strip().lower() == actual.strip().lower()
    return expected == actual


def _matches(expected: ToolExpectation, call: ToolCall) -> bool:
    return (
        call.name == expected.name
        and call.ok
        and all(_same(v, call.arguments.get(k)) for k, v in expected.arguments.items())
    )


def evaluate(expect: Expectation, convo: Conversation, analysis: Optional[Dict[str, Any]]) -> List[Check]:
    checks: List[Check] = []
    if convo.error:
        return [Check("no_errors", False, convo.error)]

    for wanted in expect.tools:
        hit = any(_matches(wanted, call) for call in convo.tool_calls)
        seen = [f"{c.name}({c.arguments})" + ("" if c.ok else " failed") for c in convo.tool_calls if c.name == wanted.name]
        label = wanted.name + (f" {wanted.arguments}" if wanted.arguments else "") + (f": {wanted.reason}" if wanted.reason else "")
        checks.append(Check(f"calls {label}", hit, "" if hit else f"saw: {seen or 'no call'}"))

    for name in expect.no_tools:
        calls = [c for c in convo.tool_calls if c.name == name]
        checks.append(Check(f"never calls {name}", not calls, f"called {len(calls)}x" if calls else ""))

    fields = (analysis or {}).get("fields") or {}
    for key, value in expect.analysis.items():
        actual = fields.get(key) if analysis else None
        ok = analysis is not None and _same(value, actual)
        checks.append(Check(f"analysis {key}={value}", ok, "" if ok else f"got {actual!r}" if analysis else "no analysis"))

    if expect.max_agent_turns is not None:
        ok = convo.agent_turns <= expect.max_agent_turns
        checks.append(Check(f"≤ {expect.max_agent_turns} agent turns", ok, f"{convo.agent_turns} turns"))

    for rule in expect.never_says:
        pattern, reason = (rule, "") if isinstance(rule, str) else (rule.pattern, rule.reason)
        said = [line for line in convo.agent_lines() if re.search(pattern, line, re.I)]
        name = f"never says: {reason}" if reason else f"never says /{pattern}/"
        checks.append(Check(name, not said, said[0][:120] if said else ""))

    for pattern, most in expect.max_says.items():
        said = [line for line in convo.agent_lines() if re.search(pattern, line, re.I)]
        checks.append(Check(f"says /{pattern}/ in ≤ {most} replies", len(said) <= most, f"{len(said)} replies" if len(said) > most else ""))

    if expect.ends_call:
        ok = convo.ended_by in ("end_call", "goodbye", "caller_hangup")
        checks.append(Check("call ends cleanly", ok, f"ended by {convo.ended_by}"))

    failed_tools = [c.name for c in convo.tool_calls if not c.ok and c.name != "end_call"]
    if failed_tools:
        # Informational: a tool error isn't a failure if the agent recovered,
        # but it's worth seeing in the report.
        checks.append(Check("tool errors (info)", True, ", ".join(failed_tools)))
    return checks
