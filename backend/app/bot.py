"""
Conversa — the voice agent runtime. One generic bot runs every agent.

Per call:
  1. Resolve the agent: web → /start body.agent_id (default "demo"); phone →
     the agent that owns the dialed number (fallback "demo").
  2. Build STT / LLM / TTS, turn-taking, tools and prompt from its config.
  3. Run one Pipecat pipeline:

    transport.in → STT → user aggregator (VAD + turn strategies) → LLM (+ tools)
                → sanitizer → TTS → transport.out → assistant aggregator

  4. Save the call report and POST it to the agent's post-call webhook.

Transports: browser WebRTC (Studio test calls, the landing demo) and Twilio /
Telnyx / Plivo media-stream WebSockets (phone numbers) via the Pipecat runner.

Run:  uv run python -m app.bot            (web + phone on http://localhost:7860)
"""
from __future__ import annotations

import asyncio
import hmac
import os
import re
import uuid
import wave
from dataclasses import dataclass
from typing import Any, Dict, Optional

import httpx
import structlog
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.frames.frames import (
    EndWorkerFrame,
    ErrorFrame,
    Frame,
    LLMMessagesAppendFrame,
    LLMRunFrame,
    TTSSpeakFrame,
)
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
from pipecat.workers.runner import WorkerRunner

from app.agent.post_call import after_call
from app.agent.sanitizer import SpeechSanitizer, TranscriptFilter
from app.agent.state import CallState
from app.agent.tools import build_tools, register_tools
from app.agents.prompting import call_variables, render_first_message, render_system_prompt
from app.agents.repo import AgentRecord, AgentRepo
from app.agents.schema import AgentConfig
from app.agents.turns import build_turn_params, effective_end_of_turn
from app.campaigns import service as campaigns
from app.config import BACKEND_DIR, get_app_config
from app.core.store import Doc, init_db, warm_pool
from app.core.writer import CallWriter
from app.observers.metrics import setup_observers
from app.services import BuiltServices, build_services

logger = structlog.get_logger(__name__)

DEMO_AGENT_ID = "demo"
REFUSAL = "Sorry, this agent isn't available."

# The agent said goodbye: if the caller was also signing off, hang up for them
# (models often say goodbye without calling end_call).
_FAREWELL = re.compile(r"\b(goodbye|bye|have a (great|wonderful|good|nice|lovely) (day|evening)|take care)\b", re.I)
_CALLER_DONE = re.compile(
    r"\b(bye|goodbye|that'?s (all|it|everything)|nothing( else)?|no,? thanks?|no,? thank you|thank(s| you)|dhanyavad|shukriya)\b",
    re.I,
)
_VAR_NAME = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]{0,63}$")
MAX_VARIABLES = 50
MAX_VARIABLE_CHARS = 500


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
                    self._state.record.add_line("user", content.strip(), data={"typed": True})
        await self.push_frame(frame, direction)


# ── agent resolution ──────────────────────────────────────────────────────────

def _request_variables(raw: Any) -> Dict[str, str]:
    """Per-call {{variable}} overrides from the /start body (untrusted input)."""
    if not isinstance(raw, dict):
        return {}
    out: Dict[str, str] = {}
    for key, value in list(raw.items())[:MAX_VARIABLES]:
        if isinstance(key, str) and _VAR_NAME.match(key) and isinstance(value, (str, int, float, bool)):
            out[key] = str(value)[:MAX_VARIABLE_CHARS]
    return out


def _token_ok(given: Any) -> bool:
    """Non-public agents need the admin token on web calls (open when unset: local dev)."""
    expected = os.getenv("ADMIN_TOKEN", "").strip()
    if not expected:
        return True
    return isinstance(given, str) and hmac.compare_digest(given.strip().encode(), expected.encode())


async def resolve_agent(
    channel: str, body: Dict[str, Any], to_number: Optional[str]
) -> tuple[Optional[AgentRecord], Optional[str]]:
    """(agent, None) for a call that may proceed, or (None, reason) to refuse it."""
    try:
        if channel == "phone":
            agent = (await AgentRepo.by_phone_number(to_number)) if to_number else None
            agent = agent or await AgentRepo.get(DEMO_AGENT_ID)
        else:
            agent_id = body.get("agent_id")
            agent_id = agent_id.strip() if isinstance(agent_id, str) and agent_id.strip() else DEMO_AGENT_ID
            agent = await AgentRepo.get(agent_id)
    except Exception:
        logger.exception("agent.lookup_failed")
        return None, "lookup_failed"
    if agent is None:
        return None, "not_found"
    if agent.archived:
        return None, "archived"
    if channel == "web" and not agent.is_public and not _token_ok(body.get("admin_token")):
        return None, "unauthorized"
    return agent, None


@dataclass
class OutboundCall:
    agent: AgentRecord
    campaign_id: str
    contact: Doc
    variables: Dict[str, str]


async def resolve_outbound(body: Dict[str, Any]) -> Optional[OutboundCall]:
    """A campaign call placed by the dialer: the stream parameters carry the
    contact id, attempt and a signed token. Anything that doesn't verify is
    refused, so /ws can't be used to impersonate a campaign call."""
    try:
        found = await campaigns.contact_for_call(str(body.get("contact_id")), body.get("attempt"), body.get("token"))
        if found is None:
            return None
        campaign, contact = found
        agent = await AgentRepo.get(campaign.agent_id)
    except Exception:
        logger.exception("agent.outbound_lookup_failed")
        return None
    if agent is None or agent.archived:
        return None
    variables = _request_variables(contact.variables or {})
    return OutboundCall(agent=agent, campaign_id=campaign.id, contact=contact, variables=variables)


# ── helpers ───────────────────────────────────────────────────────────────────

async def _warm_llm(provider: str, model: Optional[str], system_prompt: str) -> None:
    """Prime the free cloud LLM's connection and prompt cache while the first
    message plays, so the caller's first question doesn't pay the cold start."""
    if provider != "ollama" or not model:
        return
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


def _call_recorder(call_id: str) -> Optional[FrameProcessor]:
    """Dev only (RECORD_CALLS=1): save the caller's audio track to
    backend/data/recordings/<call_id>.wav, e.g. to benchmark speech recognition
    on real voices. Never enable for real callers without their consent."""
    if not os.getenv("RECORD_CALLS"):
        return None
    from pipecat.processors.audio.audio_buffer_processor import AudioBufferProcessor

    recorder = AudioBufferProcessor(num_channels=1, auto_start_recording=True)
    out_dir = BACKEND_DIR / "data" / "recordings"

    @recorder.event_handler("on_track_audio_data")
    async def save(_proc, user_audio: bytes, _bot_audio: bytes, sample_rate: int, _channels: int) -> None:
        if not user_audio:
            return
        out_dir.mkdir(parents=True, exist_ok=True)
        with wave.open(str(out_dir / f"{call_id}.wav"), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(sample_rate)
            w.writeframes(user_audio)
        logger.info("call.recorded", path=str(out_dir / f"{call_id}.wav"))

    return recorder


def _pricing_provider(name: str) -> str:
    return "anthropic" if name.startswith("anthropic") else name


# ── the call ──────────────────────────────────────────────────────────────────

async def run_bot(
    transport: BaseTransport,
    state: CallState,
    runner_args: RunnerArguments,
    agent: AgentRecord,
    overrides: Optional[Dict[str, str]] = None,
) -> None:
    config = agent.config
    app_cfg = get_app_config()
    record = state.record
    record.agent_name = agent.name
    state.variables = call_variables(config, overrides)
    system_prompt = render_system_prompt(config, overrides)
    first_message = render_first_message(config, overrides) if config.first_message_mode == "assistant_first" else ""

    svc: BuiltServices = build_services(config, system_prompt)
    end_of_turn = effective_end_of_turn(config.turn_taking, svc.stt_owns_turns)
    # The call report lives in memory and is saved by an ordered background
    # writer: the call never waits on a database round trip.
    record.stack = {**svc.record_stack(), "end_of_turn": end_of_turn}
    record.start(CallWriter())

    tools, handlers = build_tools(config) if not svc.llm_is_mock else (None, {})
    register_tools(svc.llm, config, handlers)
    context = LLMContext(tools=tools) if tools else LLMContext()

    turn_strategies, mute_strategies, vad_params = build_turn_params(
        config.turn_taking, svc.stt_owns_turns, first_message=config.first_message_mode == "assistant_first"
    )
    user_aggregator, assistant_aggregator = LLMContextAggregatorPair(
        context,
        user_params=LLMUserAggregatorParams(
            vad_analyzer=SileroVADAnalyzer(params=vad_params),
            user_turn_strategies=turn_strategies,
            user_mute_strategies=mute_strategies,
            user_idle_timeout=config.call.idle_timeout_secs,
        ),
    )

    recorder = _call_recorder(state.session_id)
    pipeline = Pipeline(
        [
            transport.input(),
            svc.stt,
            TranscriptFilter(),  # drop noise-only transcripts ("3.", "uh")
            TypedInputLogger(state),
            user_aggregator,
            svc.llm,
            # Never speak leaked tool-call JSON / junk tokens; enforce reply length.
            SpeechSanitizer(max_words=config.call.max_reply_words, one_question=config.call.one_question_per_turn),
            svc.tts,
            transport.output(),
            *([recorder] if recorder else []),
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
        # The browser learns which tool ran, never its arguments or results.
        # Tools emit their own short action cards.
        rtvi_observer_params=RTVIObserverParams(
            function_call_report_level={"*": RTVIFunctionCallReportLevel.NAME},
        ),
    )
    setup_observers(
        worker,
        {"stt": svc.stt_name, "llm": _pricing_provider(svc.llm_name), "tts": svc.tts_name},
        record,
    )
    runner = WorkerRunner(handle_sigint=runner_args.handle_sigint)
    await runner.add_workers(worker)

    async def hang_up(say: str, stage: str, outcome: Optional[str] = None) -> None:
        state.ending = True
        record.mark_stage(stage)
        if outcome:
            record.set_outcome(outcome)
        frames: list[Frame] = [TTSSpeakFrame(say)] if say.strip() else []
        await worker.queue_frames([*frames, EndWorkerFrame(reason=stage)])

    # ── transcript persistence ────────────────────────────────────────────────
    last_user_text = ""
    idle_checks = 0

    @user_aggregator.event_handler("on_user_turn_started")
    async def on_user_turn_started(_agg, _strategy) -> None:
        nonlocal idle_checks
        idle_checks = 0  # the caller is back

    @user_aggregator.event_handler("on_user_turn_stopped")
    async def on_user_turn_stopped(_agg, _strategy, message) -> None:
        nonlocal last_user_text
        if message.content:
            last_user_text = message.content
            record.add_line("user", message.content)

    @assistant_aggregator.event_handler("on_assistant_turn_stopped")
    async def on_assistant_turn_stopped(_agg, message) -> None:
        if not message.content:
            return
        record.add_line("assistant", message.content, interrupted=message.interrupted)
        if (
            config.call.end_call_enabled
            and not state.ending
            and not message.interrupted
            and _FAREWELL.search(message.content)
            and _CALLER_DONE.search(last_user_text)
        ):
            state.ending = True
            record.mark_stage("ended_by_agent")
            await worker.queue_frames([EndWorkerFrame(reason="goodbye said")])

    # ── caller went quiet ─────────────────────────────────────────────────────
    @user_aggregator.event_handler("on_user_turn_idle")
    async def on_user_turn_idle(_agg) -> None:
        nonlocal idle_checks
        if state.ending:
            return
        idle_checks += 1
        limit = config.call.max_idle_checks
        if limit and idle_checks > limit:
            await hang_up(config.call.idle_goodbye, "idle_timeout", "idle_timeout")
            return
        record.mark_stage("idle_check")
        record.skip_next_latency()
        if svc.llm_is_mock:
            await worker.queue_frames([TTSSpeakFrame("Are you still there?")])
        else:
            await worker.queue_frames(
                [LLMMessagesAppendFrame(messages=[{"role": "developer", "content": config.call.idle_prompt}], run_llm=True)]
            )

    # ── hard cap on call length ───────────────────────────────────────────────
    async def duration_cap() -> None:
        await asyncio.sleep(config.call.max_duration_secs)
        if not state.ending:
            await hang_up(config.call.max_duration_message, "time_limit", "time_limit")

    cap_task = asyncio.create_task(duration_cap())

    # ── errors ────────────────────────────────────────────────────────────────
    @worker.event_handler("on_pipeline_error")
    async def on_pipeline_error(_worker, frame: ErrorFrame) -> None:
        category = getattr(frame.category, "value", frame.category)
        record.mark_stage("error", detail=str(frame.error)[:200], category=str(category or "unknown"), fatal=bool(frame.fatal))
        if frame.fatal:
            record.set_outcome("error")

    # ── connection lifecycle ──────────────────────────────────────────────────
    @worker.rtvi.event_handler("on_client_ready")
    async def on_client_ready(_rtvi) -> None:
        await worker.queue_frames(
            [
                RTVIServerMessageFrame(
                    data={
                        "type": "session",
                        "session_id": state.session_id,
                        "agent": {"id": agent.id, "name": agent.name, "version": agent.version},
                        "stack": {**svc.session_stack(), "end_of_turn": end_of_turn},
                    }
                )
            ]
        )

    @transport.event_handler("on_client_connected")
    async def on_client_connected(_transport, _client) -> None:
        logger.info("call.connected", session_id=state.session_id, channel=state.channel, agent_id=agent.id)
        record.mark_stage("connected")
        if state.contact is not None:
            await campaigns.call_started(state.contact, state.session_id, config.call.max_duration_secs)
        asyncio.create_task(_warm_llm(svc.llm_name, svc.llm_model, system_prompt))
        asyncio.create_task(warm_pool())
        if config.first_message_mode != "assistant_first":
            return  # user_first: wait for the caller
        if first_message:
            # Fixed first message: no LLM round trip, so the caller hears the agent at once.
            await worker.queue_frames([TTSSpeakFrame(first_message)])
        else:
            await worker.queue_frames([LLMRunFrame()])  # no fixed message: the LLM opens

    @transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(_transport, _client) -> None:
        logger.info("call.disconnected", session_id=state.session_id)
        await runner.cancel()

    try:
        await runner.run()
    except Exception:
        logger.exception("call.failed", session_id=state.session_id)
        record.mark_stage("error", detail="runtime exception")
        record.set_outcome("error")
    finally:
        cap_task.cancel()
        await record.finish()  # final save, after every queued write has landed
        logger.info("call.ended", session_id=state.session_id, outcome=record.outcome)
        await after_call(config, state)


async def refuse_call(transport: BaseTransport, runner_args: RunnerArguments, reason: str) -> None:
    """Tell the caller the agent isn't available, then hang up. No call record."""
    svc = build_services(AgentConfig(), "")
    phone = not isinstance(runner_args, SmallWebRTCRunnerArguments)
    pipeline = Pipeline([transport.input(), svc.tts, transport.output()])
    worker = PipelineWorker(
        pipeline,
        params=PipelineParams(audio_in_sample_rate=8000 if phone else 16000, audio_out_sample_rate=8000 if phone else 24000),
        idle_timeout_secs=runner_args.pipeline_idle_timeout_secs,
    )
    runner = WorkerRunner(handle_sigint=runner_args.handle_sigint)
    await runner.add_workers(worker)

    @worker.rtvi.event_handler("on_client_ready")
    async def on_client_ready(_rtvi) -> None:
        await worker.queue_frames([RTVIServerMessageFrame(data={"type": "error", "reason": reason, "message": REFUSAL})])

    @transport.event_handler("on_client_connected")
    async def on_client_connected(_transport, _client) -> None:
        await worker.queue_frames([TTSSpeakFrame(REFUSAL), EndWorkerFrame(reason=f"refused: {reason}")])

    @transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(_transport, _client) -> None:
        await runner.cancel()

    await runner.run()


async def bot(runner_args: RunnerArguments) -> None:
    """Entry point called by the Pipecat runner for every new call."""
    await init_db()
    transport = await create_transport(runner_args, TRANSPORT_PARAMS)

    call_data = runner_args.call_data
    channel = "web" if isinstance(runner_args, SmallWebRTCRunnerArguments) else "phone"
    body: Dict[str, Any] = runner_args.body if isinstance(runner_args.body, dict) else {}
    if not body and call_data is not None and isinstance(call_data.get("body"), dict):
        body = call_data.get("body")  # phone: custom parameters from the media stream

    outbound: Optional[OutboundCall] = None
    if channel == "phone" and body.get("contact_id"):
        outbound = await resolve_outbound(body)
        agent, refusal = (outbound.agent, None) if outbound else (None, "invalid_campaign_call")
    else:
        agent, refusal = await resolve_agent(channel, body, call_data.to_number if call_data else None)
    if agent is None:
        logger.warning("call.refused", channel=channel, reason=refusal, agent_id=body.get("agent_id"))
        await refuse_call(transport, runner_args, refusal or "unavailable")
        return

    requested_id = body.get("session_id") if isinstance(body.get("session_id"), str) else None
    session_id = runner_args.session_id or (call_data.call_id if call_data else None) or requested_id
    state = CallState(
        session_id=session_id or uuid.uuid4().hex,
        channel=channel,
        caller_number=outbound.contact.phone if outbound else (call_data.from_number if call_data else None),
        agent_id=agent.id,
        agent_version=agent.version,
        campaign_id=outbound.campaign_id if outbound else None,
        contact=outbound.contact if outbound else None,
    )
    variables = outbound.variables if outbound else _request_variables(body.get("variables"))
    await run_bot(transport, state, runner_args, agent, variables)


if __name__ == "__main__":
    from app.server import main

    main()
