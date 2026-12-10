import json

import httpx
import pytest

from app import llm
from app.llm import client as llm_client

OK = {"choices": [{"message": {"content": "hi"}}], "usage": {"total_tokens": 3}}


@pytest.fixture
def no_sleep(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    waits: list = []

    async def sleep(secs):
        waits.append(secs)

    monkeypatch.setattr(llm_client, "_sleep", sleep)
    return waits


def scripted(*responses: httpx.Response):
    queue = list(responses)
    seen: list = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return queue.pop(0)

    return httpx.AsyncClient(transport=httpx.MockTransport(handler)), seen


async def test_rate_limits_are_retried_as_the_provider_asks(no_sleep):
    http, seen = scripted(
        httpx.Response(429, headers={"retry-after": "1.5"}, text="slow down"),
        httpx.Response(429, text="slow down"),
        httpx.Response(200, json=OK),
    )
    result = await llm.chat([{"role": "user", "content": "x"}], client=http)
    assert result.content == "hi" and result.usage == {"total_tokens": 3}
    assert len(seen) == 3 and no_sleep == [1.5, 4.0]


async def test_gives_up_after_the_last_retry(no_sleep):
    http, seen = scripted(*[httpx.Response(429, text="slow down") for _ in range(2)])
    with pytest.raises(llm.LLMUnavailable, match="HTTP 429"):
        await llm.chat([], client=http, retries=1)
    assert len(seen) == 2


async def test_overloads_are_retried(no_sleep):
    http, seen = scripted(httpx.Response(503, text="overloaded"), httpx.Response(200, json=OK))
    result = await llm.chat([{"role": "user", "content": "x"}], client=http)
    assert result.content == "hi" and len(seen) == 2 and no_sleep == [2.0]


async def test_timeouts_are_retried(no_sleep):
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise httpx.ReadTimeout("slow", request=request)
        return httpx.Response(200, json=OK)

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    result = await llm.chat([{"role": "user", "content": "x"}], client=http)
    assert result.content == "hi" and calls == 2 and no_sleep == [2.0]

    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    with pytest.raises(llm.LLMUnavailable, match="ConnectError"):
        await llm.chat([], client=httpx.AsyncClient(transport=httpx.MockTransport(down)), retries=1)


async def test_long_waits_and_bad_requests_are_not_retried(no_sleep):
    http, seen = scripted(httpx.Response(429, headers={"retry-after": "600"}))
    with pytest.raises(llm.LLMUnavailable):
        await llm.chat([], client=http)
    http, seen_400 = scripted(httpx.Response(400, text="bad request"))
    with pytest.raises(llm.LLMUnavailable, match="HTTP 400"):
        await llm.chat([], client=http)
    assert len(seen) == len(seen_400) == 1 and no_sleep == []


async def test_request_payload(no_sleep):
    http, seen = scripted(httpx.Response(200, json=OK))
    await llm.chat(
        [{"role": "user", "content": "x"}],
        json_mode=True,
        temperature=0,
        client=http,
    )
    body = json.loads(seen[0].content)
    assert body["model"] == "gpt-4.1-mini" and body["response_format"] == {"type": "json_object"}
    assert body["temperature"] == 0 and str(seen[0].url) == "https://api.openai.com/v1/chat/completions"
    assert "reasoning_effort" not in body
