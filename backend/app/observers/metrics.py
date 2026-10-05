"""
Conversa Ai — Metrics Observers.

Wires Pipecat's TurnTrackingObserver (built into the worker),
UserBotLatencyObserver and ServiceMetricsObserver into SQLite, and streams the
headline numbers to the browser as RTVI server messages:

    {"type": "metric", "name": "user_to_bot", "value_ms": 612.3}
"""
from __future__ import annotations

from typing import Optional

import structlog
from pipecat.observers.service_metrics_observer import (
    ServiceLatencyRecord,
    ServiceMetricsObserver,
    ServiceUsageKind,
    ServiceUsageRecord,
)
from pipecat.observers.turn_tracking_observer import TurnTrackingObserver
from pipecat.observers.user_bot_latency_observer import LatencyBreakdown, UserBotLatencyObserver
from pipecat.pipeline.worker import PipelineWorker
from pipecat.processors.frameworks.rtvi.frames import RTVIServerMessageFrame

from app.core.cost import estimate_llm_cost, estimate_stt_cost, estimate_tts_cost
from app.core.store import MetricRepo, TurnRepo, UsageRepo, _new_id
from app.core.writer import CallWriter

logger = structlog.get_logger(__name__)


def _service_of(processor: str) -> str:
    for svc in ("STT", "LLM", "TTS"):
        if svc in processor:
            return svc.lower()
    return "unknown"


def setup_observers(
    worker: PipelineWorker, session_id: str, providers: dict[str, str], writer: CallWriter
) -> None:
    """Attach latency / usage observers. `providers` maps stt|llm|tts → provider name.

    All DB writes go through the call's background writer; nothing here waits on Postgres.
    """
    current_turn_id: Optional[str] = None
    turn_count = 0

    turn_obs = worker.turn_tracking_observer or TurnTrackingObserver()
    latency_obs = UserBotLatencyObserver()
    metrics_obs = ServiceMetricsObserver()

    async def send(data: dict) -> None:
        await worker.queue_frames([RTVIServerMessageFrame(data=data)])

    @turn_obs.event_handler("on_turn_started")
    async def on_turn_started(_obs, _turn_number: int) -> None:
        nonlocal current_turn_id, turn_count
        turn_count += 1
        current_turn_id = _new_id()
        writer.submit(TurnRepo.create, session_id, turn_count, turn_id=current_turn_id)

    @turn_obs.event_handler("on_turn_ended")
    async def on_turn_ended(_obs, _turn_number: int, _duration: float, was_interrupted: bool) -> None:
        nonlocal current_turn_id
        if current_turn_id:
            writer.submit(TurnRepo.update, current_turn_id, was_interrupted=was_interrupted)
        current_turn_id = None

    @latency_obs.event_handler("on_latency_measured")
    async def on_latency_measured(_obs, latency: float) -> None:
        latency_ms = latency * 1000.0
        if current_turn_id:
            writer.submit(TurnRepo.update, current_turn_id, user_to_bot_latency_ms=latency_ms)
            writer.submit(MetricRepo.record, current_turn_id, "user_to_bot", latency_ms)
        await send({"type": "metric", "name": "user_to_bot", "value_ms": round(latency_ms, 1)})

    @latency_obs.event_handler("on_latency_breakdown")
    async def on_latency_breakdown(_obs, breakdown: LatencyBreakdown) -> None:
        if not current_turn_id:
            return
        contributions = [
            {"label": c.label, "owner": c.owner, "ms": round(c.duration_secs * 1000.0, 1)}
            for c in breakdown.contributions
        ]
        writer.submit(
            MetricRepo.record,
            current_turn_id,
            "latency_breakdown",
            breakdown.total_secs * 1000.0,
            extra={"contributions": contributions},
        )

    @metrics_obs.event_handler("on_service_latency")
    async def on_service_latency(_obs, record: ServiceLatencyRecord) -> None:
        proc = record.processor.split("#")[0] if record.processor else "unknown"
        stage = f"{_service_of(proc)}_{record.kind.value}"
        value_ms = record.seconds * 1000.0
        if current_turn_id:
            writer.submit(
                MetricRepo.record, current_turn_id, stage, value_ms, processor=record.processor, model=record.model
            )
        await send({"type": "metric", "name": stage, "value_ms": round(value_ms, 1)})

    @metrics_obs.event_handler("on_service_usage")
    async def on_service_usage(_obs, record: ServiceUsageRecord) -> None:
        if not current_turn_id:
            return
        model = record.model or ""
        fields: dict = {"processor": record.processor, "model": record.model}
        if record.kind == ServiceUsageKind.STT:
            fields["stt_audio_seconds"] = record.audio_seconds
            fields["estimated_cost_usd"] = estimate_stt_cost(
                providers.get("stt", ""), model, record.audio_seconds or 0
            )
        elif record.kind == ServiceUsageKind.LLM:
            fields.update(
                prompt_tokens=record.prompt_tokens,
                completion_tokens=record.completion_tokens,
                total_tokens=record.total_tokens,
                cache_read_tokens=record.cache_read_input_tokens,
                cache_creation_tokens=record.cache_creation_input_tokens,
                estimated_cost_usd=estimate_llm_cost(
                    providers.get("llm", ""), model, record.prompt_tokens or 0, record.completion_tokens or 0
                ),
            )
        elif record.kind == ServiceUsageKind.TTS:
            fields["tts_characters"] = record.characters
            fields["estimated_cost_usd"] = estimate_tts_cost(
                providers.get("tts", ""), model, record.characters or 0
            )
        writer.submit(UsageRepo.record, current_turn_id, service=str(record.kind.value), **fields)

    if worker.turn_tracking_observer is None:
        worker.add_observer(turn_obs)
    worker.add_observer(latency_obs)
    worker.add_observer(metrics_obs)
