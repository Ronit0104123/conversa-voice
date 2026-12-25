from datetime import date
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from openai.types.chat import ChatCompletion

from app.agent.order_model import MODEL, OrderModel, expected_update
from app.agent.order_replies import order_readout
from app.agents.templates import demo_agent_config

TODAY = date(2026, 12, 18)
VARIABLES = demo_agent_config().variables


def messages(text):
    return [{"role": "assistant", "content": order_readout(VARIABLES)}, {"role": "user", "content": text}]


def test_only_exact_orders_after_a_full_readout_are_eligible():
    for text in ["नहीं", "cancel कर दो", "confirm कर दो?", "हाँ, लेकिन रुको", "Saturday को मत भेजना"]:
        assert expected_update(messages(text), VARIABLES, TODAY) is None
    assert expected_update(messages("हाँ")[1:], VARIABLES, TODAY) is None
    assert expected_update(messages("Saturday को भेज दो"), VARIABLES, TODAY)["delivery_date"] == "2026-12-19"
    assert expected_update(messages("हाँ"), VARIABLES, TODAY)["action"] == "confirm"


@pytest.mark.parametrize("action", ["confirm", "cancel"])
async def test_proposal_has_to_match_the_requested_update(action):
    import json

    order = OrderModel("unused", VARIABLES, TODAY)
    args = json.dumps({"order_id": VARIABLES["order_id"], "action": action})
    call = {"id": "c1", "type": "function", "function": {"name": "update_order", "arguments": args}}
    response = ChatCompletion(
        id="test", model=MODEL, created=1, object="chat.completion",
        choices=[{"index": 0, "finish_reason": "tool_calls", "message": {"role": "assistant", "tool_calls": [call]}}],
    )
    order.client.chat.completions.create = AsyncMock(return_value=response)
    service = Mock()
    service.get_llm_adapter.return_value.get_llm_invocation_params.return_value = {"messages": [], "tools": []}
    try:
        stream = await order.propose(SimpleNamespace(get_messages=lambda: messages("हाँ")), service)
        if action == "confirm":
            chunk, = [c async for c in stream]
            assert chunk.choices[0].delta.tool_calls[0].function.arguments == args
        else:
            assert stream is None
    finally:
        await order.client.close()


def test_voice_benchmarks_distinguish_the_opt_in_model(monkeypatch):
    from app.evals.voice.suite import voice_model

    config = demo_agent_config()
    monkeypatch.setenv("GROQ_API_KEY", "test")
    monkeypatch.delenv("GROQ_ORDER_FAST_PATH", raising=False)
    original = voice_model(config)
    assert "groq:" not in original
    monkeypatch.setenv("GROQ_ORDER_FAST_PATH", "1")
    assert voice_model(config) == f"{original} + groq:{MODEL}"
    config.tools[0].url = "https://example.com/orders"
    assert voice_model(config) == original
