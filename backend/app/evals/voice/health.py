"""
Checks every voice test call gets, whatever its scenario expects: the things a
caller notices even when the call "works". A silent greeting, a line the
agent never heard, a "नहीं" that came through as a yes, the agent starting to
talk while they're mid-sentence, a slow answer. One bad moment fails the call,
so a run surfaces single failures instead of averaging them away.

Talking over is measured on the audio itself, not from the turn log's
cut_off flag: a caller line split into two turns is harmless when the agent
waits, and the flag can't tell.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Sequence

from app.evals.checks import Check

GREETING_SECS = 3.0  # from the caller picking up to the agent's first sound
MAX_REPLY_MS = 3500  # from the end of the caller's speech to the agent's voice
HEARD_WITHIN_SECS = 8.0  # a caller line's transcript lands this soon after they stop
STOP_WITHIN_SECS = 1.0  # cut into, the agent goes quiet this soon

PAUSE = "|"  # in a scripted caller line: a pause in their speech
NEGATIONS = frozenset({"नहीं", "नही", "नहि", "मत", "no", "not", "nahi", "nahin", "never", "don't", "dont"})


def plain(line: str) -> str:
    """A scripted caller line without its pause marks."""
    return " ".join(part.strip() for part in line.split(PAUSE) if part.strip())


def _words(text: str) -> List[str]:
    return [w for w in re.split(r"[\s,.!?;:।॥\"'()—–-]+", text.lower()) if w]


def negated(text: str) -> bool:
    # Tokenization splits apostrophes. Preserve English negative contractions.
    return any(w in NEGATIONS for w in _words(re.sub(r"n['’]t\b", " not", text, flags=re.I)))


@dataclass
class Spoken:
    """One caller line as it went down the line."""

    text: str
    start: datetime
    end: datetime
    expect_heard: bool = True  # False for words said over a greeting that may be muted
    cuts_in: bool = False  # said over the agent on purpose
    agent_started_at: Optional[float] = None  # secs into the line the agent began talking over it
    agent_stopped_at: Optional[float] = None  # secs into the line the agent went quiet (None: it didn't)
    truncated: bool = False


def _at(line: Dict[str, Any]) -> datetime:
    return datetime.fromisoformat(line["at"])


def heard_for(spoken: Sequence[Spoken], transcript: Sequence[Dict[str, Any]]) -> List[str]:
    """What the agent's speech-to-text made of each caller line: the caller
    turns that landed between it starting and the next line (or a few seconds)."""
    users = [line for line in transcript if line["role"] == "user"]
    heard = []
    for i, line in enumerate(spoken):
        until = line.end + timedelta(seconds=HEARD_WITHIN_SECS)
        if i + 1 < len(spoken):
            until = min(until, spoken[i + 1].start)
        heard.append(" ".join(u["text"] for u in users if line.start - timedelta(seconds=0.5) <= _at(u) < until))
    return heard


def health_checks(
    spoken: Sequence[Spoken],
    transcript: Sequence[Dict[str, Any]],
    stages: Sequence[Dict[str, Any]],
    latencies_ms: Sequence[float],
    greeting_secs: Optional[float],
) -> List[Check]:
    """`greeting_secs`: when the agent speaks first, how long its first sound
    took (None if it doesn't speak first; inf if it never spoke)."""
    checks: List[Check] = []
    if greeting_secs is not None:
        ok = greeting_secs <= GREETING_SECS
        detail = "no greeting audio" if greeting_secs == float("inf") else f"{greeting_secs:.1f} s"
        checks.append(Check(f"greeting starts within {GREETING_SECS:.0f} s", ok, detail))

    errors = [s for s in stages if s.get("code") == "error"]
    checks.append(Check("no pipeline errors", not errors, "; ".join(str(s.get("detail", "")) for s in errors)[:300]))

    truncated = [s.text for s in spoken if s.truncated]
    if truncated:
        checks.append(Check("caller finished speaking before hangup", False, "; ".join(truncated)))
    heard = heard_for(spoken, transcript)
    pairs = [(s, h) for s, h in zip(spoken, heard) if s.expect_heard]
    missed = [s.text for s, h in pairs if not h.strip()]
    checks.append(Check("heard every caller line", not missed, "; ".join(f'missed "{t}"' for t in missed)))

    flipped = [(s.text, h) for s, h in pairs if h.strip() and negated(s.text) and not negated(h)]
    if any(negated(s.text) for s, _ in pairs):
        detail = "; ".join(f'said "{t}", heard "{h}"' for t, h in flipped)
        checks.append(Check('kept every "no"', not flipped, detail))

    over = [s for s in spoken if s.expect_heard and s.agent_started_at is not None]
    detail = "; ".join(f'started {s.agent_started_at:.1f} s into "{s.text}"' for s in over)
    checks.append(Check("agent never talked over the caller", not over, detail))

    cut_ins = [s for s in spoken if s.cuts_in]
    if cut_ins:
        late = [s for s in cut_ins if s.agent_stopped_at is None or s.agent_stopped_at > STOP_WITHIN_SECS]
        detail = "; ".join(
            f'kept talking through "{s.text}"' if s.agent_stopped_at is None else f"stopped after {s.agent_stopped_at * 1000:.0f} ms"
            for s in late
        )
        checks.append(Check(f"agent stopped within {STOP_WITHIN_SECS:.0f} s when cut off", not late, detail))

    slow = [ms for ms in latencies_ms if ms > MAX_REPLY_MS]
    detail = ", ".join(f"{ms:g} ms" for ms in slow) if slow else ""
    checks.append(Check(f"every reply within {MAX_REPLY_MS / 1000:.1f} s", not slow, detail))
    return checks
