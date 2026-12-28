"""Optional, bounded inference for unambiguous stock order decisions."""
from __future__ import annotations

import asyncio
import json
import os
from datetime import date

from loguru import logger
from openai import AsyncOpenAI
from openai.types.chat import ChatCompletionChunk

from app.agent.order_replies import caller_turn, follows_readout, local_receipts, next_weekday, order_readout, receipt, requested_weekday

MODEL = "openai/gpt-oss-20b"


def enabled(config) -> bool:
    return bool(os.getenv("GROQ_ORDER_FAST_PATH") == "1" and os.getenv("GROQ_API_KEY") and local_receipts(config))


def expected_update(messages: list, variables: dict, today: date) -> dict | None:
    """Only a fully played order question and an exact answer are eligible."""
    if not messages or messages[-1].get("role") != "user":
        return None
    previous, _ = caller_turn(messages)
    readout = order_readout(variables)
    if not readout or not follows_readout(previous, readout) or not variables.get("order_id"):
        return None
    if receipt(messages, "confirm"):
        return {"order_id": variables["order_id"], "action": "confirm"}
    weekday = requested_weekday(messages)
    if weekday:
        day = next_weekday(weekday, today).isoformat()
        if receipt(messages, "reschedule", day):
            return {"order_id": variables["order_id"], "action": "reschedule", "delivery_date": day}
    return None


class OrderModel:
    """Accept a single exact model-selected tool call, never model speech."""

    def __init__(self, key: str, variables: dict, today: date):
        self.client = AsyncOpenAI(api_key=key, base_url="https://api.groq.com/openai/v1", max_retries=0)
        self.variables = variables
        self.today = today

    async def propose(self, context, service):
        expected = expected_update(context.get_messages(), self.variables, self.today)
        if not expected:
            return None
        try:
            params = service.get_llm_adapter().get_llm_invocation_params(
                context, system_instruction=service._settings.system_instruction,
                convert_developer_to_user=not service.supports_developer_role,
            )
            async with asyncio.timeout(1.0):
                result = await self.client.chat.completions.create(
                    model=MODEL, messages=params["messages"], tools=params["tools"],
                    reasoning_effort="low", max_completion_tokens=400,
                )
            choice = result.choices[0]
            calls = choice.message.tool_calls or []
            if choice.finish_reason != "tool_calls" or choice.message.content or len(calls) != 1:
                return None
            call = calls[0]
            if not call.id or call.function.name != "update_order" or json.loads(call.function.arguments) != expected:
                return None
            # Adapt the validated completion to Pipecat's streaming interface.
            # It still goes through speculation, cancellation and the tool guard.
            chunk = ChatCompletionChunk(
                id=result.id, created=result.created, model=result.model, object="chat.completion.chunk",
                choices=[{"index": 0, "finish_reason": "tool_calls",
                          "delta": {"tool_calls": [dict(call.model_dump(), index=0)]}}], usage=result.usage,
            )
            logger.info("Validated Groq order proposal")
            return _Completion(chunk)
        except Exception as exc:
            logger.debug("Order inference fallback: {}", type(exc).__name__)
            return None


class _Completion:
    def __init__(self, chunk):
        self.chunk = chunk

    async def __aiter__(self):
        yield self.chunk
