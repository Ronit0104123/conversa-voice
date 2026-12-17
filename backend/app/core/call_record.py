"""
The call report, built in memory while the call runs and saved as one `calls` row.

Everything about a call (stage codes, transcript, actions, latency, usage) is
appended here, never awaited on. The row is created at call start, saved after
new transcript lines / actions (coalesced: at most one save queued at a time,
and it snapshots the latest state when it runs), and finalized at hang-up.
"""
from __future__ import annotations

import statistics
import time
from collections import defaultdict
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Dict, List, Optional

from app.core.store import CallRepo

if TYPE_CHECKING:
    from app.core.writer import CallWriter

# Outcomes, strongest first: one that says more about the call wins over a
# weaker one (a successful tool call beats a plain "completed"; an error beats
# a normal ending). `completed` / `abandoned` are only defaults at hang-up.
OUTCOMES = ["transferred", "tool_used", "error", "time_limit", "idle_timeout", "completed", "abandoned"]

# Stage codes recorded on the call (in order of occurrence):
#   connected, tool_called (name), tool_failed (name, error), idle_check,
#   idle_timeout, time_limit, ended_by_agent, error (detail), ended


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.isoformat(timespec="milliseconds")


def _p95(values: List[float]) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(len(ordered) * 0.95))]


class CallRecord:
    def __init__(
        self,
        call_id: str,
        *,
        channel: str = "web",
        caller_number: Optional[str] = None,
        stack: Optional[Dict[str, Any]] = None,
        agent_id: Optional[str] = None,
        agent_version: Optional[int] = None,
        agent_name: Optional[str] = None,
    ) -> None:
        self.call_id = call_id
        self.channel = channel
        self.caller_number = caller_number
        self.agent_id = agent_id
        self.agent_version = agent_version
        # Display name, for the post-call webhook only (the row keys on agent_id).
        self.agent_name = agent_name
        # Post-call analysis (app/analysis), filled in after hang-up.
        self.analysis: Optional[Dict[str, Any]] = None
        # The call's audio file (app/recording), set when the call ends:
        # {file, sample_rate, channels, duration_secs}.
        self.recording: Optional[Dict[str, Any]] = None
        # Per-turn timing (app/quality/turn_log.py): {turns, agent_speech}.
        # Kept current during the call and saved with every checkpoint.
        self.turn_log: Dict[str, Any] = {}
        # Set after hang-up (app/quality/flags.py): flagged turns and the
        # call's turn-taking numbers.
        self.flags: List[Dict[str, Any]] = []
        self.quality: Dict[str, Any] = {}
        # Monotonic time of the call's first recorded sample; turn timestamps
        # are seconds from here (see mark_clock).
        self._clock_start: Optional[float] = None
        self.judged_until: Optional[float] = None  # monotonic end of the audio behind Smart Turn's latest verdict
        self.stack: Dict[str, Any] = stack or {}
        self.started_at = _now()
        self.ended_at: Optional[datetime] = None
        self.outcome: Optional[str] = None
        self.stages: List[Dict[str, Any]] = []
        self.transcript: List[Dict[str, Any]] = []
        self.turn_count = 0
        self.latencies_ms: List[float] = []
        self.stage_ms: Dict[str, List[float]] = defaultdict(list)
        self.turn_breakdowns: List[Dict[str, Any]] = []
        self.speculations: Dict[str, int] = {}  # kept | redone | withdrawn (app/agents/speculation.py)
        self.usage: Dict[str, float] = defaultdict(float)
        self._writer: Optional["CallWriter"] = None
        self._save_queued = False

    # ── the call's clock ──────────────────────────────────────────────────────
    def mark_clock(self) -> None:
        """Start the call's clock (once), at the caller's first audio
        (app/recording/sync.py maps it onto the recording)."""
        if self._clock_start is None:
            self._clock_start = time.monotonic()

    @property
    def clock_started(self) -> bool:
        return self._clock_start is not None

    def clock_of(self, monotonic: float) -> Optional[float]:
        """A time.monotonic() reading on the call's clock."""
        if self._clock_start is None:
            return None
        return round(max(monotonic - self._clock_start, 0.0), 3)

    def note_judged(self, monotonic: float) -> None:
        """Smart Turn is judging the caller's audio up to this moment."""
        self.judged_until = monotonic

    def elapsed(self) -> float:
        """Seconds since the clock started (starting it if needed)."""
        self.mark_clock()
        return round(time.monotonic() - self._clock_start, 3)

    # ── recording ─────────────────────────────────────────────────────────────
    def add_line(self, role: str, text: str, *, data: Optional[Dict] = None, interrupted: bool = False) -> None:
        line: Dict[str, Any] = {"role": role, "text": text, "at": _iso(_now())}
        if interrupted:
            line["interrupted"] = True
        if data:
            line["data"] = data
        self.transcript.append(line)
        if role == "user":
            self.turn_count += 1
        self.checkpoint()

    def mark_stage(self, code: str, **detail: Any) -> None:
        """Append a stage; an exact repeat of the previous one is ignored."""
        last = self.stages[-1] if self.stages else None
        if last and last["code"] == code and {k: v for k, v in last.items() if k not in ("code", "at")} == detail:
            return
        self.stages.append({"code": code, "at": _iso(_now()), **detail})

    def has_stage(self, code: str) -> bool:
        return any(s["code"] == code for s in self.stages)

    def set_outcome(self, outcome: str) -> None:
        if outcome not in OUTCOMES:
            return
        if self.outcome is None or OUTCOMES.index(outcome) < OUTCOMES.index(self.outcome):
            self.outcome = outcome

    def skip_next_latency(self) -> None:
        """The next bot reply isn't an answer to the caller (e.g. an idle
        check-in), so its "response time" must not count."""
        self._skip_latency = True

    def add_latency(self, ms: float) -> bool:
        """Record a caller-perceived response time; False if it was skipped."""
        if getattr(self, "_skip_latency", False):
            self._skip_latency = False
            return False
        self.latencies_ms.append(round(ms, 1))
        return True

    def add_stage_latency(self, stage: str, ms: float) -> None:
        self.stage_ms[stage].append(round(ms, 1))

    def add_turn_breakdown(self, total_ms: float, parts: Dict[str, float]) -> None:
        """Where one reply's response time went: endpointing wait, transcription,
        turn detection, LLM, TTS… in order, summing to `total_ms`."""
        self.turn_breakdowns.append({"total_ms": round(total_ms, 1), "parts": {k: round(v, 1) for k, v in parts.items()}})

    def note_speculation(self, how: str) -> None:
        self.speculations[how] = self.speculations.get(how, 0) + 1

    def add_usage(self, **amounts: Optional[float]) -> None:
        for key, value in amounts.items():
            if value:
                self.usage[key] += value

    # ── persistence ───────────────────────────────────────────────────────────
    def start(self, writer: "CallWriter") -> None:
        """Create the row (queued; the call never waits on it)."""
        self._writer = writer
        writer.submit(CallRepo.create, self.call_id, started_at=self.started_at, **self.fields())

    def checkpoint(self) -> None:
        """Queue a save unless one is already waiting (it will include this change)."""
        if self._writer is None or self._save_queued:
            return
        self._save_queued = True
        self._writer.submit(self._save)

    async def _save(self) -> None:
        self._save_queued = False
        await CallRepo.save(self.call_id, **self.fields())

    async def finish(self, reason: str = "ended") -> None:
        """Final save at hang-up, after every queued write has landed."""
        self.ended_at = _now()
        self.mark_stage(reason)
        self.set_outcome("completed" if self.turn_count else "abandoned")
        if self._writer is not None:
            self._writer.submit(self._save)
            await self._writer.close()

    # ── the row ───────────────────────────────────────────────────────────────
    def metrics(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {"user_to_bot_ms": list(self.latencies_ms)}
        if self.latencies_ms:
            out["p50_ms"] = round(statistics.median(self.latencies_ms), 1)
            out["p95_ms"] = _p95(self.latencies_ms)
        out["stages"] = {k: round(statistics.median(v), 1) for k, v in self.stage_ms.items() if v}
        out["turn_breakdowns"] = list(self.turn_breakdowns)
        if self.speculations:
            out["speculations"] = dict(self.speculations)
        return out

    def duration_secs(self) -> Optional[float]:
        return round((self.ended_at - self.started_at).total_seconds(), 1) if self.ended_at else None

    def fields(self) -> Dict[str, Any]:
        return {
            "agent_id": self.agent_id,
            "agent_version": self.agent_version,
            "ended_at": self.ended_at,
            "duration_secs": self.duration_secs(),
            "channel": self.channel,
            "caller_number": self.caller_number,
            "outcome": self.outcome,
            "stages": list(self.stages),
            "transcript": list(self.transcript),
            "turn_count": self.turn_count,
            "metrics": self.metrics(),
            "usage": {k: round(v, 6) for k, v in self.usage.items()},
            "stack": self.stack,
            "analysis": self.analysis,
            "recording": self.recording,
            "turn_log": self.turn_log,
            "flags": self.flags,
            "quality": self.quality,
        }

    # ── reporting ─────────────────────────────────────────────────────────────
    def summary(self) -> Dict[str, Any]:
        """The call as a CallSummary (same shape as GET /api/calls)."""
        metrics = self.metrics()
        cost = self.usage.get("cost_usd")
        return {
            "id": self.call_id,
            "agent_id": self.agent_id,
            "agent_name": self.agent_name,
            "agent_version": self.agent_version,
            "started_at": _iso(self.started_at),
            "ended_at": _iso(self.ended_at) if self.ended_at else None,
            "channel": self.channel,
            "caller_number": self.caller_number,
            "outcome": self.outcome,
            "stages": [s["code"] for s in self.stages],
            "duration_secs": self.duration_secs(),
            "turn_count": self.turn_count,
            "latency_p50_ms": metrics.get("p50_ms"),
            "latency_p95_ms": metrics.get("p95_ms"),
            "estimated_cost_usd": round(cost, 6) if cost else None,
            "stack": self.stack,
            "analysis_outcome": (self.analysis or {}).get("outcome"),
            "flag_count": len(self.flags),
        }

    def webhook_payload(self, variables: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
        """Body of the post-call webhook (event "call.ended")."""
        return {
            "event": "call.ended",
            "call": self.summary(),
            "transcript": list(self.transcript),
            "stages": list(self.stages),
            "metrics": self.metrics(),
            "usage": {k: round(v, 6) for k, v in self.usage.items()},
            "variables": dict(variables or {}),
            "analysis": self.analysis,
            "flags": list(self.flags),
        }
