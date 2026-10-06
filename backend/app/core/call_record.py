"""
The call report, built in memory while the call runs and saved as one `calls` row.

Everything about a call (stage codes, transcript, actions, latency, usage) is
appended here, never awaited on. The row is created at call start, saved after
new transcript lines / actions (coalesced: at most one save queued at a time,
and it snapshots the latest state when it runs), and finalized at hang-up.
"""
from __future__ import annotations

import statistics
from collections import defaultdict
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Dict, List, Optional

from app.core.store import CallRepo

if TYPE_CHECKING:
    from app.core.writer import CallWriter

# Stronger outcomes win over weaker ones (a booking beats "info").
_OUTCOME_PRIORITY = ["transferred", "booked", "rescheduled", "cancelled", "refill", "info"]

# Stage codes recorded on the call (in order of occurrence):
#   connected, identified_by_phone, verified, not_found, registered,
#   slots_offered, booked, rescheduled, cancelled, refill_requested,
#   transferred, emergency, ended_by_agent, caller_idle, time_cap, ended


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
    ) -> None:
        self.call_id = call_id
        self.channel = channel
        self.caller_number = caller_number
        self.stack: Dict[str, Any] = stack or {}
        self.started_at = _now()
        self.ended_at: Optional[datetime] = None
        self.patient_id: Optional[str] = None
        self.outcome: Optional[str] = None
        self.stages: List[Dict[str, Any]] = []
        self.transcript: List[Dict[str, Any]] = []
        self.turn_count = 0
        self.latencies_ms: List[float] = []
        self.stage_ms: Dict[str, List[float]] = defaultdict(list)
        self.usage: Dict[str, float] = defaultdict(float)
        self._writer: Optional["CallWriter"] = None
        self._save_queued = False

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
        if self.stages and self.stages[-1]["code"] == code:
            return
        self.stages.append({"code": code, "at": _iso(_now()), **detail})

    def has_stage(self, code: str) -> bool:
        return any(s["code"] == code for s in self.stages)

    def set_outcome(self, outcome: str) -> None:
        if outcome not in _OUTCOME_PRIORITY:
            return
        if self.outcome is None or _OUTCOME_PRIORITY.index(outcome) < _OUTCOME_PRIORITY.index(self.outcome):
            self.outcome = outcome

    def add_latency(self, ms: float) -> None:
        self.latencies_ms.append(round(ms, 1))

    def add_stage_latency(self, stage: str, ms: float) -> None:
        self.stage_ms[stage].append(round(ms, 1))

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
        if self.outcome is None:
            self.outcome = "info" if self.turn_count else "abandoned"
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
        return out

    def fields(self) -> Dict[str, Any]:
        duration = round((self.ended_at - self.started_at).total_seconds(), 1) if self.ended_at else None
        usage = {k: round(v, 6) for k, v in self.usage.items()}
        return {
            "ended_at": self.ended_at,
            "duration_secs": duration,
            "channel": self.channel,
            "caller_number": self.caller_number,
            "patient_id": self.patient_id,
            "outcome": self.outcome,
            "stages": list(self.stages),
            "transcript": list(self.transcript),
            "turn_count": self.turn_count,
            "metrics": self.metrics(),
            "usage": usage,
            "stack": self.stack,
        }
