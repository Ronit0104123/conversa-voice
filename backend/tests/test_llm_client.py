import json

import httpx
import pytest

from app import llm
from app.llm import client as llm_client

OK = {"choices": [{"message": {"content": "hi"}}], "usage": {"total_tokens": 3}}


@pytest.fixture
def no_sleep(monkeypatch):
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
    result = await llm.chat([{"role": "user", "content": "x"}], provider="ollama", client=http)
    assert result.content == "hi" and result.usage == {"total_tokens": 3}
    assert len(seen) == 3 and no_sleep == [1.5, 4.0]


async def test_gives_up_after_the_last_retry(no_sleep):
    http, seen = scripted(*[httpx.Response(429, text="slow down") for _ in range(2)])
    with pytest.raises(llm.LLMUnavailable, match="HTTP 429"):
        await llm.chat([], provider="ollama", client=http, retries=1)
    assert len(seen) == 2


async def test_long_waits_and_other_errors_are_not_retried(no_sleep):
    http, seen = scripted(httpx.Response(429, headers={"retry-after": "600"}))
    with pytest.raises(llm.LLMUnavailable):
        await llm.chat([], provider="ollama", client=http)
    http, seen_500 = scripted(httpx.Response(500, text="boom"))
    with pytest.raises(llm.LLMUnavailable, match="HTTP 500"):
        await llm.chat([], provider="ollama", client=http)
    assert len(seen) == len(seen_500) == 1 and no_sleep == []


async def test_request_payload(no_sleep):
    http, seen = scripted(httpx.Response(200, json=OK))
    await llm.chat(
        [{"role": "user", "content": "x"}],
        provider="ollama",
        model="m",
        json_mode=True,
        reasoning_effort="low",
        temperature=0,
        client=http,
    )
    body = json.loads(seen[0].content)
    assert body["model"] == "m" and body["response_format"] == {"type": "json_object"}
    assert body["reasoning_effort"] == "low" and body["temperature"] == 0
