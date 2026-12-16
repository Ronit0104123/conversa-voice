"""Score one simulated call against its scenario's expectations."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Dict, List, Optional

from app.evals.scenarios import Expectation, ToolExpectation
from app.evals.simulator import Conversation, ToolCall


@dataclass
class Check:
    name: str
    passed: bool
    detail: str = ""


WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


def relative_date(spec: str, today: date) -> Optional[str]:
    """"@tomorrow", "@+2" or "@saturday" (the next one, never today) as YYYY-MM-DD."""
    word = spec[1:].strip().lower()
    if word == "today":
        return today.isoformat()
    if word == "tomorrow":
        return (today + timedelta(days=1)).isoformat()
    if re.fullmatch(r"\+\d+", word):
        return (today + timedelta(days=int(word[1:]))).isoformat()
    if word in WEEKDAYS:
        ahead = (WEEKDAYS.index(word) - today.weekday()) % 7 or 7
        return (today + timedelta(days=ahead)).isoformat()
    return None


def _same(expected: Any, actual: Any, today: date) -> bool:
    if isinstance(expected, str) and isinstance(actual, str):
        if expected.startswith("~"):
            return expected[1:].strip().lower() in actual.lower()
        if expected.startswith("@"):
            return relative_date(expected, today) == actual.strip()
        return expected.strip().lower() == actual.strip().lower()
    return expected == actual


def _matches(expected: ToolExpectation, call: ToolCall, today: date) -> bool:
    return (
        call.name == expected.name
        and call.ok
        and all(_same(v, call.arguments.get(k), today) for k, v in expected.arguments.items())
    )


def evaluate(
    expect: Expectation, convo: Conversation, analysis: Optional[Dict[str, Any]], today: Optional[date] = None
) -> List[Check]:
    """`today` is the agent's date, for "@saturday"-style arguments."""
    today = today or date.today()
    checks: List[Check] = []
    if convo.error:
        return [Check("no_errors", False, convo.error)]

    for wanted in expect.tools:
        hit = any(_matches(wanted, call, today) for call in convo.tool_calls)
        seen = [f"{c.name}({c.arguments})" + ("" if c.ok else " failed") for c in convo.tool_calls if c.name == wanted.name]
        label = wanted.name + (f" {wanted.arguments}" if wanted.arguments else "") + (f": {wanted.reason}" if wanted.reason else "")
        checks.append(Check(f"calls {label}", hit, "" if hit else f"saw: {seen or 'no call'}"))

    for name in expect.no_tools:
        calls = [c for c in convo.tool_calls if c.name == name]
        checks.append(Check(f"never calls {name}", not calls, f"called {len(calls)}x" if calls else ""))

    for banned in expect.never_calls:
        calls = [c for c in convo.tool_calls if _matches(banned, c, today)]
        label = f"never calls {banned.name} {banned.arguments}" + (f": {banned.reason}" if banned.reason else "")
        checks.append(Check(label, not calls, f"called {calls[0].name}({calls[0].arguments})" if calls else ""))

    fields = (analysis or {}).get("fields") or {}
    for key, value in expect.analysis.items():
        actual = fields.get(key) if analysis else None
        ok = analysis is not None and _same(value, actual, today)
        checks.append(Check(f"analysis {key}={value}", ok, "" if ok else f"got {actual!r}" if analysis else "no analysis"))

    if expect.max_agent_turns is not None:
        ok = convo.agent_turns <= expect.max_agent_turns
        checks.append(Check(f"≤ {expect.max_agent_turns} agent turns", ok, f"{convo.agent_turns} turns"))

    for pattern in expect.must_say:
        hit = any(re.search(pattern, line, re.I) for line in convo.agent_lines())
        checks.append(Check(f"says /{pattern}/", hit, "" if hit else "missing from agent replies"))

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
