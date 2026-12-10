"""
Text LLM calls outside a live call: post-call analysis and the eval harness.

All of them go to OpenAI's chat completions API. Live calls don't use this;
Pipecat's own service streams there.
"""
from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

import httpx

from app.config import get_models_config, get_secrets

# Longest we'll wait on one rate-limit response before giving up.
_MAX_RETRY_WAIT_SECS = 30.0
_sleep = asyncio.sleep  # patched in tests

class LLMUnavailable(Exception):
    """The provider can't be used (no key) or didn't answer."""


@dataclass
class ChatResult:
    message: Dict[str, Any]
    latency_ms: float
    usage: Dict[str, Any] = field(default_factory=dict)

    @property
    def content(self) -> str:
        return (self.message.get("content") or "").strip()

    @property
    def tool_calls(self) -> List[Dict[str, Any]]:
        return list(self.message.get("tool_calls") or [])


def _bearer(provider: str) -> Dict[str, str]:
    key = get_secrets().key_for(provider)
    if not key:
        raise LLMUnavailable(f"No API key set for {provider}.")
    return {"Authorization": f"Bearer {key}"}


def endpoint(provider: str = "openai") -> tuple[str, Dict[str, str]]:
    """Base URL and auth headers for the chat API."""
    if provider != "openai":
        raise LLMUnavailable(f"{provider} isn't part of the stack.")
    return "https://api.openai.com/v1", _bearer("openai")


def default_model(provider: str) -> Optional[str]:
    return get_models_config().provider_config("llm", provider).get("model")


async def chat(
    messages: List[Dict[str, Any]],
    *,
    provider: str = "openai",
    model: Optional[str] = None,
    tools: Optional[List[Dict[str, Any]]] = None,
    max_tokens: int = 800,
    temperature: Optional[float] = None,
    json_mode: bool = False,
    client: Optional[httpx.AsyncClient] = None,
    timeout: float = 60,
    retries: int = 2,
) -> ChatResult:
    """One chat completion. Rate limits (429), overloads (5xx), timeouts and
    dropped connections are retried up to `retries` times, waiting as long as
    the provider asks; latency is that of the request that succeeded."""
    base_url, headers = endpoint(provider)
    payload: Dict[str, Any] = {
        "model": model or default_model(provider),
        "messages": messages,
        "max_tokens": max_tokens,
    }
    if tools:
        payload["tools"] = tools
    if temperature is not None:
        payload["temperature"] = temperature
    if json_mode:
        payload["response_format"] = {"type": "json_object"}

    async def post(http: httpx.AsyncClient) -> tuple[httpx.Response, float]:
        for attempt in range(retries + 1):
            started = time.perf_counter()
            try:
                response = await http.post(f"{base_url}/chat/completions", json=payload, headers=headers)
            except httpx.TransportError as e:  # a timeout or a dropped connection: try again
                if attempt == retries:
                    raise LLMUnavailable(f"{provider} request failed: {type(e).__name__}") from e
                await _sleep(float(2 ** (attempt + 1)))
                continue
            except httpx.HTTPError as e:
                raise LLMUnavailable(f"{provider} request failed: {type(e).__name__}") from e
            latency_ms = round((time.perf_counter() - started) * 1000, 1)
            wait = _retry_wait(response, attempt)
            retryable = response.status_code == 429 or response.status_code >= 500
            if not retryable or attempt == retries or wait > _MAX_RETRY_WAIT_SECS:
                return response, latency_ms
            await _sleep(wait)
        raise AssertionError("unreachable")

    if client is None:
        async with httpx.AsyncClient(timeout=timeout) as own:
            response, latency_ms = await post(own)
    else:
        response, latency_ms = await post(client)

    if response.status_code != 200:
        raise LLMUnavailable(f"{provider} returned HTTP {response.status_code}: {response.text[:200]}")
    try:
        body = response.json()
        message = body["choices"][0]["message"]
    except (ValueError, KeyError, IndexError) as e:
        raise LLMUnavailable(f"{provider} returned an unexpected body") from e
    return ChatResult(message=message, latency_ms=latency_ms, usage=body.get("usage") or {})


def _retry_wait(response: httpx.Response, attempt: int) -> float:
    try:
        return max(0.0, float(response.headers.get("retry-after", "")))
    except ValueError:
        return float(2 ** (attempt + 1))
