"""
Conversa — the voice agent runtime. One generic bot runs every agent.

Per call:
  1. Resolve the agent: web → /start body.agent_id (default "demo"); phone →
     the agent that owns the dialed number.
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
from typing import Any, Dict, Optional

import structlog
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

from app.agent.order_privacy import OrderTurnGuard, protected_customer
from app.agent.order_replies import local_receipts, order_readout, stock_order
from app.agent.post_call import after_call
from app.agent.acknowledge import QuickAcknowledgment, awaiting_reply
from app.agent.fillers import ToolFiller, fixed_lines
from app.agent.sanitizer import SpeechSanitizer, TranscriptFilter
from app.agent.state import CallState
from app.agent.tools import build_tools, mutual_goodbye, order_tool_selector, register_tools
from app.api.demo_tools.local import shared_transport
from app.agents.prompting import agent_date, call_variables, render_first_message, render_system_prompt
from app.agents.repo import AgentRecord, AgentRepo
from app.agents.schema import AgentConfig
from app.agents.turns import build_turn_params, effective_end_of_turn
from app.agents.early_pause import EarlyPauseVAD
from app.agents.speculation import SpeculativeSmartTurnStopStrategy
from app.config import get_app_config
from app.api.inbound import claim_stream, inbound_agent
from app.core.store import init_db, warm_pool
from app.core.writer import CallWriter
from app.recording.recorder import CallRecorder
from app.recording.sync import AudioClock
from app.recording.store import recording_path
from app.observers.metrics import setup_observers
from app.quality.turn_log import TurnLogObserver
from app.services import BuiltServices, build_services

logger = structlog.get_logger(__name__)

DEMO_AGENT_ID = "demo"
REFUSAL = "Sorry, this agent isn't available."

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
            agent = await inbound_agent(to_number) if to_number else None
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


# ── helpers ───────────────────────────────────────────────────────────────────

def _recorder(config: AgentConfig, state: CallState, sample_rate: int) -> Optional[CallRecorder]:
    """The call's audio recorder, if the agent records calls."""
    path = recording_path(state.session_id) if config.call.record_audio else None
    return CallRecorder(state.record, path, sample_rate) if path else None


def _early_pause(strategy: SpeculativeSmartTurnStopStrategy, stt):
    async def paused() -> None:
        if hasattr(stt, "finalize_early"):
            await stt.finalize_early()
        await strategy.early_pause()

    return paused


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
    state.order.today = agent_date(config) if local_receipts(config) else None
    system_prompt = render_system_prompt(config, overrides)
    first_message = render_first_message(config, overrides) if config.first_message_mode == "assistant_first" else ""

    svc: BuiltServices = build_services(config, system_prompt)
    end_of_turn = effective_end_of_turn(config.turn_taking)
    # The call report lives in memory and is saved by an ordered background
    # writer: the call never waits on a database round trip.
    record.stack = {**svc.record_stack(), "end_of_turn": end_of_turn}
    record.start(CallWriter())

    tools, handlers = build_tools(config, transport=shared_transport()) if not svc.llm_is_mock else (None, {})
    register_tools(svc.llm, config, handlers)
    if hasattr(svc.tts, "keep_ready"):
        svc.tts.keep_ready(fixed_lines(config))
    if config.call.acknowledgment.strip() and hasattr(svc.tts, "keep_tight"):
        svc.tts.keep_tight(config.call.acknowledgment)
    context = LLMContext(tools=tools) if tools else LLMContext()

    customer = protected_customer(config, state.variables)
    stock = not svc.llm_is_mock and stock_order(config)

    if customer and stock and hasattr(svc.tts, "keep_readout") and (readout := order_readout(state.variables)):
        svc.tts.keep_readout(readout)

    guard = OrderTurnGuard(
        customer, state, config.call.end_call_enabled, smart_turn=end_of_turn == "smart_turn",
        greeting=first_message if stock else "",
        select_tools=order_tool_selector(tools) if stock and tools and config.call.end_call_enabled else None,
    ) if customer else None

    def answered_without_llm(text: str) -> bool:
        if guard is None:
            return False
        return guard.veto_speculation([*context.get_messages(), {"role": "user", "content": text}])

    hold_orders = bool(guard and local_receipts(config) and hasattr(svc.llm, "settle_order"))
    if hold_orders:
        svc.llm.hold_local_orders = True
        from app.agent.order_model import MODEL, OrderModel, enabled

        if enabled(config):
            svc.llm.order_model = OrderModel(os.environ["GROQ_API_KEY"], state.variables, state.order.today)
            record.stack["order_model"] = f"groq:{MODEL}"

    def on_speculation(verdict: str) -> None:
        record.note_speculation(verdict)
        if hold_orders:
            svc.llm.settle_order(verdict)

    turn_strategies, mute_strategies, vad_params = build_turn_params(
        config.turn_taking,
        first_message=config.first_message_mode == "assistant_first",
        order_call=bool(customer),
        on_judged=record.note_judged,  # the turn log's heard_until
        veto=answered_without_llm,
        on_speculation=on_speculation,
    )
    vad = EarlyPauseVAD(params=vad_params)
    sure_turn = None  # no Smart Turn: the acknowledgment has no verdict to wait for
    for strategy in turn_strategies.stop or []:
        if not isinstance(strategy, SpeculativeSmartTurnStopStrategy):
            continue
        # One word ("क्या?", "हां,") is often the start of more, and so is a remark or sign-off.
        sure_turn = lambda strategy=strategy: (
            strategy.smart_turn_sure and len(strategy.last_turn_text.split()) > 1 and awaiting_reply(strategy.last_turn_text)
        )
        if hasattr(svc.llm, "on_speculation_withdrawn"):
            svc.llm.on_speculation_withdrawn = strategy.withdrawn_downstream
        vad.on_pause = _early_pause(strategy, svc.stt)
        vad.on_resume = strategy.resumed
    user_aggregator, assistant_aggregator = LLMContextAggregatorPair(
        context,
        user_params=LLMUserAggregatorParams(
            vad_analyzer=vad,
            user_turn_strategies=turn_strategies,
            user_mute_strategies=mute_strategies,
            user_idle_timeout=config.call.idle_timeout_secs,
        ),
    )

    phone = state.channel == "phone"
    in_rate = 8000 if phone else 16000
    recorder = _recorder(config, state, in_rate)
    pipeline = Pipeline(
        [
            transport.input(),
            svc.stt,
            TranscriptFilter(),  # drop noise-only transcripts ("3.", "uh")
            TypedInputLogger(state),
            AudioClock(record),  # the call's clock, as turn detection hears the caller
            user_aggregator,
            *([guard] if guard else []),
            svc.llm,
            # Never speak leaked tool-call JSON / junk tokens; enforce reply length.
            SpeechSanitizer(max_words=config.call.max_reply_words, one_question=config.call.one_question_per_turn),
            ToolFiller(config, record, context),  # no dead air while a tool runs
            *([QuickAcknowledgment(config.call.acknowledgment, config.call.acknowledgment_delay_secs, record,
                                  sure=sure_turn)]
              if config.call.acknowledgment.strip() else []),  # "जी," while a slow reply is written
            svc.tts,
            transport.output(),
            *([recorder] if recorder else []),
            assistant_aggregator,
        ]
    )

    worker = PipelineWorker(
        pipeline,
        params=PipelineParams(
            enable_metrics=app_cfg.metrics.get("enable_metrics", True),
            enable_usage_metrics=app_cfg.metrics.get("enable_usage_metrics", True),
            audio_in_sample_rate=in_rate,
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
        {"stt": svc.stt_name, "llm": svc.llm_name, "tts": svc.tts_name},
        record,
    )
    turn_log = TurnLogObserver(record, end_of_turn, recorded=recorder is not None)
    worker.add_observer(turn_log)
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
            and mutual_goodbye(message.content, last_user_text)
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
    warmup = None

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
                        "recording": recorder is not None,
                    }
                )
            ]
        )

    @transport.event_handler("on_client_connected")
    async def on_client_connected(_transport, _client) -> None:
        nonlocal warmup
        logger.info("call.connected", session_id=state.session_id, channel=state.channel, agent_id=agent.id)
        record.mark_stage("connected")
        asyncio.create_task(warm_pool())
        if config.first_message_mode != "assistant_first":
            return  # user_first: wait for the caller
        if first_message:
            if warmup is None:
                warmup = asyncio.create_task(svc.warm_llm())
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
        if warmup is not None:
            warmup.cancel()
            await asyncio.gather(warmup, return_exceptions=True)
        if recorder is not None:
            recorder.finish()
        turn_log.close()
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

    expected_agent = None
    if channel == "phone":
        if runner_args.transport_type == "twilio" and call_data:
            expected_agent = claim_stream(call_data)
        if not expected_agent:
            await runner_args.websocket.close(code=1008)
            return

    agent, refusal = await resolve_agent(channel, body, call_data.to_number if call_data else None)
    if expected_agent and (not agent or agent.id != expected_agent):
        await runner_args.websocket.close(code=1008)
        return
    if agent is None:
        logger.warning("call.refused", channel=channel, reason=refusal, agent_id=body.get("agent_id"))
        await refuse_call(transport, runner_args, refusal or "unavailable")
        return

    requested_id = body.get("session_id") if isinstance(body.get("session_id"), str) else None
    session_id = runner_args.session_id or (call_data.call_id if call_data else None) or requested_id
    state = CallState(
        session_id=session_id or uuid.uuid4().hex,
        channel=channel,
        caller_number=call_data.from_number if call_data else None,
        agent_id=agent.id,
        agent_version=agent.version,
    )
    await run_bot(transport, state, runner_args, agent, _request_variables(body.get("variables")))


if __name__ == "__main__":
    from app.server import main

    main()
