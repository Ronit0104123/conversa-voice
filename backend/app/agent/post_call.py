"""
Work done after a call hangs up, in order:

1. Flags: turns that probably went wrong, from the turn log (no API call).
2. Post-call analysis: structured fields from the transcript.
3. The post-call webhook, which carries the analysis and the flags.
4. The second listen (recorded calls, with an OpenAI key): each caller turn
   transcribed again, and turns where it heard something else flagged.
   Last, so it never delays the webhook.

Each step logs its own failure and never stops the next one.
"""
from __future__ import annotations

import httpx
import structlog

from app.agent.state import CallState
from app.agents.schema import AgentConfig
from app.analysis import analyze_call
from app.core.store import TEST_CHANNEL, CallRepo
from app.quality import second_pass
from app.quality.flags import flag_call, summarize

logger = structlog.get_logger(__name__)


async def run_flags(state: CallState) -> None:
    record = state.record
    try:
        record.flags = flag_call(record.turn_log)
        record.quality = summarize(record.turn_log, record.flags)
        await CallRepo.save(record.call_id, flags=record.flags, quality=record.quality)
        if record.flags:
            logger.info("call.flagged", session_id=state.session_id, flags=record.quality["flags"])
    except Exception:
        logger.exception("call.flags_failed", session_id=state.session_id)


async def run_analysis(config: AgentConfig, state: CallState) -> None:
    record = state.record
    try:
        record.analysis = await analyze_call(config, record.transcript, state.variables)
        if record.analysis:
            await CallRepo.save(record.call_id, analysis=record.analysis)
            logger.info("call.analyzed", session_id=state.session_id, outcome=record.analysis.get("outcome"))
    except Exception:
        logger.exception("call.analysis_failed", session_id=state.session_id)


async def send_post_call_webhook(config: AgentConfig, state: CallState) -> None:
    url = config.webhooks.post_call_url.strip()
    if not url:
        return
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.post(
                url, json=state.record.webhook_payload(state.variables), headers=dict(config.webhooks.headers)
            )
        logger.info("call.webhook_sent", session_id=state.session_id, status=response.status_code)
    except Exception as e:
        logger.warning("call.webhook_failed", session_id=state.session_id, error=type(e).__name__)


async def run_second_pass(config: AgentConfig, state: CallState) -> None:
    record = state.record
    if not record.recording or not second_pass.enabled():
        return
    try:
        check = await second_pass.check_call(record.call_id, record.turn_log, record.recording, config.stt.keyterms)
        if check is None:
            return
        record.flags = second_pass.all_flags(record.turn_log, check)
        record.quality = summarize(record.turn_log, record.flags)
        await CallRepo.save(record.call_id, asr_check=check, flags=record.flags, quality=record.quality)
        logger.info("call.second_pass", session_id=state.session_id, turns=len(check["turns"]), flags=record.quality["flags"])
    except Exception:
        logger.exception("call.second_pass_failed", session_id=state.session_id)


async def after_call(config: AgentConfig, state: CallState) -> None:
    await run_flags(state)
    await run_analysis(config, state)
    if state.channel == TEST_CHANNEL:
        return  # a voice test: nothing goes to the customer's webhook, and no second listen
    await send_post_call_webhook(config, state)
    await run_second_pass(config, state)
