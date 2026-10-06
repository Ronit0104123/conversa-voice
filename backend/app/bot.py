"""
Conversa Ai — voice agent entry point.

One Pipecat pipeline per call:

    transport.in → STT → user aggregator (VAD + turn detection) → LLM (+ tools)
                → TTS → transport.out → assistant aggregator

Transports: browser WebRTC (the website demo) and Twilio / Telnyx / Plivo
media-stream WebSockets (real phone numbers) via the Pipecat runner.

Run:  uv run python -m app.bot            (web + phone on http://localhost:7860)
"""
from __future__ import annotations

import asyncio
import uuid
from typing import Any

import structlog
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.audio.vad.vad_analyzer import VADParams
from pipecat.frames.frames import EndWorkerFrame, Frame, LLMMessagesAppendFrame, TTSSpeakFrame
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import (
    LLMContextAggregatorPair,
    LLMUserAggregatorParams,
)
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.processors.frameworks.rtvi import RTVIObserverParams
from pipecat.processors.frameworks.rtvi.frames import RTVIServerMessageFrame
from pipecat.processors.frameworks.rtvi.observer import RTVIFunctionCallReportLevel
from pipecat.runner.types import RunnerArguments, SmallWebRTCRunnerArguments
from pipecat.runner.utils import create_transport
from pipecat.transports.base_transport import BaseTransport, TransportParams
from pipecat.transports.websocket.fastapi import FastAPIWebsocketParams
from pipecat.turns.user_mute.always_user_mute_strategy import AlwaysUserMuteStrategy
from pipecat.turns.user_mute.function_call_user_mute_strategy import FunctionCallUserMuteStrategy
from pipecat.workers.runner import WorkerRunner

from app.agent.prompts import build_greeting, build_system_prompt
from app.agent.sanitizer import SpeechSanitizer, TranscriptFilter
from app.agent.state import CallState
from app.agent.tools import ALL_TOOLS
from app.config import get_app_config, stack_summary
from app.core.store import SessionRepo, TranscriptRepo, init_db, warm_pool
from app.core.writer import CallWriter
from app.observers.metrics import setup_observers
from app.services import build_services

logger = structlog.get_logger(__name__)


def _phone_params() -> FastAPIWebsocketParams:
    return FastAPIWebsocketParams(audio_in_enabled=True, audio_out_enabled=True)


TRANSPORT_PARAMS = {
    "webrtc": lambda: TransportParams(audio_in_enabled=True, audio_out_enabled=True),
    "twilio": _phone_params,
    "telnyx": _phone_params,
    "plivo": _phone_params,
}


class TypedInputLogger(FrameProcessor):
    """Persist caller messages typed in the web widget (RTVI send-text) to the transcript."""

    def __init__(self, state: CallState, **kwargs):
        super().__init__(**kwargs)
        self._state = state

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        await super().process_frame(frame, direction)
        if isinstance(frame, LLMMessagesAppendFrame):
            for m in frame.messages:
                content = m.get("content") if isinstance(m, dict) else None
                if m.get("role") == "user" and isinstance(content, str) and content.strip():
                    await self._state.write(
                        TranscriptRepo.add, self._state.session_id, "user", content.strip(), data={"typed": True}
                    )
        await self.push_frame(frame, direction)


async def _warm_llm(provider: str, model: str | None, system_prompt: str) -> None:
    """Prime the free cloud LLM's connection and prompt cache while the greeting plays,
    so the caller's first question doesn't pay the cold-start (~1 s)."""
    if provider != "ollama" or not model:
        return
    import httpx

    from app.config import ollama_host

    try:
        async with httpx.AsyncClient(timeout=10) as client:
            await client.post(
                f"{ollama_host()}/v1/chat/completions",
                json={
                    "model": model,
                    "max_completion_tokens": 1,
                    "messages": [{"role": "system", "content": system_prompt}, {"role": "user", "content": "hi"}],
                },
            )
    except httpx.HTTPError:
        pass


def _pricing_provider(name: str) -> str:
    return "anthropic" if name.startswith("anthropic") else name


async def run_bot(transport: BaseTransport, state: CallState, runner_args: RunnerArguments) -> None:
    app_cfg = get_app_config()
    system_prompt = build_system_prompt()
    svc = build_services(system_prompt)

    # Ordered background writes: the call never waits on a database round trip.
    state.writer = CallWriter()
    state.writer.submit(
        SessionRepo.create,
        state.session_id,
        channel=state.channel,
        caller=state.caller_number,
        provider_mode="live" if stack_summary()["live"] else "mock",
        stt_provider=svc.stt_name,
        llm_provider=svc.llm_name,
        tts_provider=svc.tts_name,
        stt_model=svc.stt_model,
        llm_model=svc.llm_model,
        tts_model=svc.tts_model,
        live_confirmed=True,
    )

    if svc.llm_is_mock:

        async def log_mock_action(card: dict) -> None:
            await state.write(TranscriptRepo.add, state.session_id, "tool", card["title"], data={"type": "action", **card})
            if card["kind"] in ("booked", "rescheduled", "cancelled", "refill"):
                await state.write(SessionRepo.set_outcome, state.session_id, card["kind"])

        svc.llm.on_action = log_mock_action

    tools = ALL_TOOLS if app_cfg.feature("tool_calling", True) and not svc.llm_is_mock else None
    context = LLMContext(tools=tools) if tools else LLMContext()

    # Callers may talk over the greeting (it's natural, and muting it dropped their
    # first sentence); only mute while a tool is mid-flight.
    mute_strategies = (
        [FunctionCallUserMuteStrategy()] if app_cfg.feature("barge_in", True) else [AlwaysUserMuteStrategy()]
    )
    user_aggregator, assistant_aggregator = LLMContextAggregatorPair(
        context,
        user_params=LLMUserAggregatorParams(
            vad_analyzer=SileroVADAnalyzer(params=VADParams(stop_secs=app_cfg.vad_stop_secs)),
            # None = let the STT recommend its strategies (Flux: its own end-of-turn
            # + eager EOT handling); otherwise Pipecat's Smart Turn v3.
            user_turn_strategies=None,
            user_mute_strategies=mute_strategies,
            user_idle_timeout=app_cfg.user_idle_secs,
        ),
    )

    pipeline = Pipeline(
        [
            transport.input(),
            svc.stt,
            TranscriptFilter(),  # drop noise-only transcripts ("3.", "uh")
            TypedInputLogger(state),
            user_aggregator,
            svc.llm,
            SpeechSanitizer(),  # never speak leaked tool-call JSON / junk tokens
            svc.tts,
            transport.output(),
            assistant_aggregator,
        ]
    )

    phone = state.channel == "phone"
    worker = PipelineWorker(
        pipeline,
        params=PipelineParams(
            enable_metrics=app_cfg.metrics.get("enable_metrics", True),
            enable_usage_metrics=app_cfg.metrics.get("enable_usage_metrics", True),
            audio_in_sample_rate=8000 if phone else 16000,
            audio_out_sample_rate=8000 if phone else 24000,
        ),
        app_resources=state,
        idle_timeout_secs=runner_args.pipeline_idle_timeout_secs,
        # PHI stays server-side: the browser learns which tool ran, never its
        # arguments or results. Tools emit their own sanitized action cards.
        rtvi_observer_params=RTVIObserverParams(
            function_call_report_level={"*": RTVIFunctionCallReportLevel.NAME},
        ),
    )
    setup_observers(
        worker,
        state.session_id,
        {"stt": svc.stt_name, "llm": _pricing_provider(svc.llm_name), "tts": svc.tts_name},
        state.writer,
    )
    runner = WorkerRunner(handle_sigint=runner_args.handle_sigint)
    await runner.add_workers(worker)

    # ── transcript persistence ────────────────────────────────────────────────
    @user_aggregator.event_handler("on_user_turn_stopped")
    async def on_user_turn_stopped(_agg, _strategy, message) -> None:
        if message.content:
            await state.write(TranscriptRepo.add, state.session_id, "user", message.content)

    @assistant_aggregator.event_handler("on_assistant_turn_stopped")
    async def on_assistant_turn_stopped(_agg, message) -> None:
        if message.content:
            await state.write(
                TranscriptRepo.add, state.session_id, "assistant", message.content, interrupted=message.interrupted
            )

    # ── caller went quiet ─────────────────────────────────────────────────────
    idle_checks = 0

    @user_aggregator.event_handler("on_user_turn_idle")
    async def on_user_turn_idle(_agg) -> None:
        nonlocal idle_checks
        if state.ending:
            return
        idle_checks += 1
        if idle_checks == 1 and not svc.llm_is_mock:
            await worker.queue_frames(
                [
                    LLMMessagesAppendFrame(
                        messages=[
                            {
                                "role": "developer",
                                "content": "The caller has been silent for a while. Briefly and kindly check whether they're still there.",
                            }
                        ],
                        run_llm=True,
                    )
                ]
            )
        elif idle_checks >= 2:
            state.ending = True
            await worker.queue_frames(
                [
                    TTSSpeakFrame("It sounds like we got disconnected. Please call back anytime. Goodbye!"),
                    EndWorkerFrame(reason="caller idle"),
                ]
            )

    # ── hard cap on call length ───────────────────────────────────────────────
    async def session_cap() -> None:
        await asyncio.sleep(app_cfg.max_session_minutes * 60)
        if not state.ending:
            state.ending = True
            await worker.queue_frames(
                [
                    TTSSpeakFrame("I'm sorry, we've reached the time limit for this call. Please call back if you need anything else. Goodbye!"),
                    EndWorkerFrame(reason="session cap"),
                ]
            )

    cap_task = asyncio.create_task(session_cap())

    # ── connection lifecycle ──────────────────────────────────────────────────
    @worker.rtvi.event_handler("on_client_ready")
    async def on_client_ready(_rtvi) -> None:
        await worker.queue_frames(
            [RTVIServerMessageFrame(data={"type": "session", "session_id": state.session_id, "stack": stack_summary()})]
        )

    @transport.event_handler("on_client_connected")
    async def on_client_connected(_transport, _client) -> None:
        logger.info("call.connected", session_id=state.session_id, channel=state.channel)
        asyncio.create_task(_warm_llm(svc.llm_name, svc.llm_model, system_prompt))
        asyncio.create_task(warm_pool())
        if app_cfg.feature("greet_on_connect", True):
            # Fixed greeting: no LLM round trip, so the caller hears Ava immediately.
            await worker.queue_frames([TTSSpeakFrame(build_greeting())])

    @transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(_transport, _client) -> None:
        logger.info("call.disconnected", session_id=state.session_id)
        await runner.cancel()

    try:
        await runner.run()
    finally:
        cap_task.cancel()
        await state.writer.close()  # flush every queued write first
        await SessionRepo.end(state.session_id)
        logger.info("call.ended", session_id=state.session_id)


async def bot(runner_args: RunnerArguments) -> None:
    """Entry point called by the Pipecat runner for every new call."""
    await init_db()
    transport = await create_transport(runner_args, TRANSPORT_PARAMS)

    body: dict[str, Any] = runner_args.body if isinstance(runner_args.body, dict) else {}
    call_data = runner_args.call_data
    session_id = runner_args.session_id or (call_data.call_id if call_data else None) or body.get("session_id")
    state = CallState(
        session_id=session_id or uuid.uuid4().hex,
        channel="web" if isinstance(runner_args, SmallWebRTCRunnerArguments) else "phone",
        caller_number=call_data.from_number if call_data else None,
    )
    await run_bot(transport, state, runner_args)


if __name__ == "__main__":
    from app.server import main

    main()
