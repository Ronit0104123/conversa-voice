"""
An agent's quality across its recent calls: how often each flag fires per
caller turn, and how long the turn-taking waits are. Broken down by agent
version, so a change to the prompt or the turn settings shows up as a
before/after.
"""
from __future__ import annotations

from collections import Counter
from typing import Any, Dict, Iterable, List, Optional

RECENT_FLAGS = 50


def _percentile(values: List[float], q: float) -> Optional[int]:
    if not values:
        return None
    ordered = sorted(values)
    return round(ordered[min(len(ordered) - 1, int(q * len(ordered)))])


def aggregate(calls: Iterable[Dict[str, Any]]) -> Dict[str, Any]:
    n, turns = 0, 0
    counts: Counter = Counter()
    end_waits: List[float] = []
    replies: List[float] = []
    for call in calls:
        q = call.get("quality") or {}
        if not q:
            continue
        n += 1
        turns += q.get("turns") or 0
        counts.update(q.get("flags") or {})
        end_waits += q.get("end_wait_ms") or []
        replies += q.get("reply_ms") or []
    return {
        "calls": n,
        "turns": turns,
        "flags": dict(counts),
        # Per caller turn, so calls of different lengths compare fairly.
        "rates": {kind: round(count / turns, 4) for kind, count in counts.items()} if turns else {},
        "end_wait_ms": {"p50": _percentile(end_waits, 0.5), "p90": _percentile(end_waits, 0.9)},
        "reply_ms": {"p50": _percentile(replies, 0.5), "p90": _percentile(replies, 0.9)},
    }


def quality_report(calls: List[Dict[str, Any]]) -> Dict[str, Any]:
    """`calls` newest first, each {id, agent_version, started_at, quality, flags}."""
    versions: Dict[int, List[Dict[str, Any]]] = {}
    for call in calls:
        if call.get("agent_version") is not None:
            versions.setdefault(int(call["agent_version"]), []).append(call)
    recent = [
        {"call_id": call["id"], "started_at": call.get("started_at"), "agent_version": call.get("agent_version"), **flag}
        for call in calls
        for flag in call.get("flags") or []
    ][:RECENT_FLAGS]
    return {
        "overall": aggregate(calls),
        "by_version": {str(v): aggregate(rows) for v, rows in sorted(versions.items(), reverse=True)},
        "recent_flags": recent,
    }
