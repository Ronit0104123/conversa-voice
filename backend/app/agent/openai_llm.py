"""
OpenAI client shared across calls, primed while the greeting plays.

Each call used to open its own TLS session to the API on the first caller
turn. From this network that handshake is a few hundred milliseconds, and it
sat on the critical path of the first reply. One process-wide connection
keeps the session, and a one-token request with the call's real system
prompt fills OpenAI's prompt cache before the caller finishes the greeting.
The spoken model stays gpt-4.1-mini.
"""
from __future__ import annotations

import asyncio
import hashlib
import time

import structlog
from openai import AsyncOpenAI, DefaultAsyncHttpxClient
from pipecat.services.openai.llm import OpenAILLMService
from pipecat.utils.http import connection_limits

logger = structlog.get_logger(__name__)

PRIME_TIMEOUT_SECS = 8.0

_http = None


def shared_http_client():
    """The process-wide HTTP client. Idle connections are kept."""
    global _http
    if _http is None:
        _http = DefaultAsyncHttpxClient(
            limits=connection_limits(max_keepalive_connections=20, max_connections=100, keepalive_expiry=None)
        )
    return _http


def prompt_cache_key(system_prompt: str) -> str:
    """Stable routing key so the prime request and the live turns share a cache."""
    return hashlib.sha256(system_prompt.encode()).hexdigest()[:32]


class PrimedOpenAILLMService(OpenAILLMService):
    """gpt-4.1-mini on a reused connection, with a head-start request per call."""

    def create_client(self, api_key=None, base_url=None, organization=None, project=None, default_headers=None, **kwargs):
        return AsyncOpenAI(
            api_key=api_key,
            base_url=base_url,
            organization=organization,
            project=project,
            http_client=shared_http_client(),
            default_headers=default_headers,
        )

    async def prime(self) -> None:
        """Open the connection and warm the prompt cache. Never raises."""
        instruction = self._settings.system_instruction or ""
        if not instruction.strip() or not self._settings.model:
            return
        params = {
            "model": self._settings.model,
            "stream": True,
            "max_completion_tokens": 1,
            "messages": [
                {"role": "system", "content": instruction},
                {"role": "user", "content": "ok"},
            ],
        }
        cache_key = (self._settings.extra or {}).get("prompt_cache_key")
        if cache_key:
            params["prompt_cache_key"] = cache_key
        started = time.perf_counter()
        try:
            stream = await asyncio.wait_for(self._client.chat.completions.create(**params), PRIME_TIMEOUT_SECS)
            try:
                async for _ in stream:
                    pass
            finally:
                await stream.close()
        except Exception as exc:
            logger.info("llm.prime_skipped", error=type(exc).__name__)
            return
        logger.info("llm.primed", ms=round((time.perf_counter() - started) * 1000))
