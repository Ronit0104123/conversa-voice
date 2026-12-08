"""
Text LLM calls outside a live call: post-call analysis, the eval harness,
the Copilot and the playground.

Every provider we support has an OpenAI-compatible chat endpoint, so one
small client covers all of them. Live calls don't use this; Pipecat's own
services stream there.
"""
from __future__ import annotations

import asyncio
import os
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

import httpx

from app.config import get_models_config, get_secrets, ollama_host

# Longest we'll wait on one rate-limit response before giving up.
_MAX_RETRY_WAIT_SECS = 30.0
_sleep = asyncio.sleep  # patched in tests

# Providers that accept OpenAI's `reasoning_effort` for gpt-oss style models.
_REASONING_PROVIDERS = {"ollama", "groq", "openai"}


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


def endpoint(provider: str) -> tuple[str, Dict[str, str]]:
    """Base URL and auth headers for a provider's OpenAI-compatible API."""
    if provider == "ollama":
        headers = {}
        if os.getenv("OLLAMA_API_KEY"):
            headers["Authorization"] = f"Bearer {os.environ['OLLAMA_API_KEY']}"
        return f"{ollama_host()}/v1", headers
    if provider == "groq":
        return "https://api.groq.com/openai/v1", _bearer("groq")
    if provider == "openai":
        return "https://api.openai.com/v1", _bearer("openai")
    if provider == "google":
        return "https://generativelanguage.googleapis.com/v1beta/openai", _bearer("google")
    if provider == "anthropic":
        return "https://api.anthropic.com/v1", _bearer("anthropic")
    raise LLMUnavailable(f"{provider} has no OpenAI-compatible chat endpoint.")


def default_model(provider: str) -> Optional[str]:
    return get_models_config().provider_config("llm", provider).get("model")


async def chat(
    messages: List[Dict[str, Any]],
    *,
    provider: str,
    model: Optional[str] = None,
    tools: Optional[List[Dict[str, Any]]] = None,
    max_tokens: int = 800,
    temperature: Optional[float] = None,
    reasoning_effort: Optional[str] = None,
    json_mode: bool = False,
    client: Optional[httpx.AsyncClient] = None,
    timeout: float = 60,
    retries: int = 2,
) -> ChatResult:
    """One chat completion. Rate limits (429) are retried up to `retries`
    times, waiting as long as the provider asks; latency is that of the
    request that succeeded."""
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
    if reasoning_effort and provider in _REASONING_PROVIDERS:
        payload["reasoning_effort"] = reasoning_effort
    if json_mode:
        payload["response_format"] = {"type": "json_object"}

    async def post(http: httpx.AsyncClient) -> tuple[httpx.Response, float]:
        for attempt in range(retries + 1):
            started = time.perf_counter()
            try:
                response = await http.post(f"{base_url}/chat/completions", json=payload, headers=headers)
            except httpx.HTTPError as e:
                raise LLMUnavailable(f"{provider} request failed: {type(e).__name__}") from e
            latency_ms = round((time.perf_counter() - started) * 1000, 1)
            wait = _retry_wait(response, attempt)
            if response.status_code != 429 or attempt == retries or wait > _MAX_RETRY_WAIT_SECS:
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
