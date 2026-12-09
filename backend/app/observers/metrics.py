"""
Conversa Ai — Metrics Observers.

Wires Pipecat's TurnTrackingObserver (built into the worker),
UserBotLatencyObserver and ServiceMetricsObserver into the call record, and streams the
headline numbers to the browser as RTVI server messages:

    {"type": "metric", "name": "user_to_bot", "value_ms": 612.3}
"""
from __future__ import annotations

import structlog
from pipecat.observers.service_metrics_observer import (
    ServiceLatencyRecord,
    ServiceMetricsObserver,
    ServiceUsageKind,
    ServiceUsageRecord,
)
from pipecat.observers.turn_tracking_observer import TurnTrackingObserver
from pipecat.observers.user_bot_latency_observer import MeasuredFrom, UserBotLatencyObserver
from pipecat.pipeline.worker import PipelineWorker
from pipecat.processors.frameworks.rtvi.frames import RTVIServerMessageFrame

from app.core.call_record import CallRecord
from app.core.cost import estimate_llm_cost, estimate_stt_cost, estimate_tts_cost

logger = structlog.get_logger(__name__)


def _service_of(processor: str) -> str:
    for svc in ("STT", "LLM", "TTS"):
        if svc in processor:
            return svc.lower()
    return "unknown"


def setup_observers(worker: PipelineWorker, providers: dict[str, str], record: CallRecord) -> None:
    """Attach latency / usage observers. `providers` maps stt|llm|tts → provider name.

    Numbers accumulate on the in-memory call record (saved with the call), so
    nothing here waits on the database.
    """
    turn_obs = worker.turn_tracking_observer or TurnTrackingObserver()
    latency_obs = UserBotLatencyObserver()
    metrics_obs = ServiceMetricsObserver()

    async def send(data: dict) -> None:
        await worker.queue_frames([RTVIServerMessageFrame(data=data)])

    @latency_obs.event_handler("on_latency_measured")
    async def on_latency_measured(_obs, latency: float) -> None:
        latency_ms = latency * 1000.0
        if not record.add_latency(latency_ms):
            return  # an idle check-in, not a reply to the caller
        await send({"type": "metric", "name": "user_to_bot", "value_ms": round(latency_ms, 1)})

    @latency_obs.event_handler("on_latency_breakdown")
    async def on_latency_breakdown(_obs, breakdown) -> None:
        if breakdown.measured_from != MeasuredFrom.USER_SILENCE:
            return  # the greeting, timed from connect, isn't a reply
        parts: dict[str, float] = {}
        for part in breakdown.contributions:
            parts[part.key] = parts.get(part.key, 0.0) + part.duration_secs * 1000.0
        record.add_turn_breakdown(breakdown.total_secs * 1000.0, parts)

    @metrics_obs.event_handler("on_service_latency")
    async def on_service_latency(_obs, record_: ServiceLatencyRecord) -> None:
        proc = record_.processor.split("#")[0] if record_.processor else "unknown"
        stage = f"{_service_of(proc)}_{record_.kind.value}"
        value_ms = record_.seconds * 1000.0
        record.add_stage_latency(stage, value_ms)
        await send({"type": "metric", "name": stage, "value_ms": round(value_ms, 1)})

    @metrics_obs.event_handler("on_service_usage")
    async def on_service_usage(_obs, usage: ServiceUsageRecord) -> None:
        model = usage.model or ""
        if usage.kind == ServiceUsageKind.STT:
            record.add_usage(
                stt_seconds=usage.audio_seconds,
                cost_usd=estimate_stt_cost(providers.get("stt", ""), model, usage.audio_seconds or 0),
            )
        elif usage.kind == ServiceUsageKind.LLM:
            record.add_usage(
                llm_prompt_tokens=usage.prompt_tokens,
                llm_completion_tokens=usage.completion_tokens,
                llm_cached_tokens=usage.cache_read_input_tokens,
                cost_usd=estimate_llm_cost(
                    providers.get("llm", ""), model, usage.prompt_tokens or 0, usage.completion_tokens or 0
                ),
            )
        elif usage.kind == ServiceUsageKind.TTS:
            record.add_usage(
                tts_characters=usage.characters,
                cost_usd=estimate_tts_cost(providers.get("tts", ""), model, usage.characters or 0),
            )

    if worker.turn_tracking_observer is None:
        worker.add_observer(turn_obs)
    worker.add_observer(latency_obs)
    worker.add_observer(metrics_obs)
