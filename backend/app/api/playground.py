"""
Public playground for the landing page: try each stage of the voice pipeline
on its own — speech-to-text, the LLM, text-to-speech — plus real latency
numbers measured on recent calls.

These endpoints are public and spend real provider credits, so every one is
rate-limited per client IP and bounded in size. Live calls use streaming
models (Deepgram Flux); the playground uses the providers' one-shot REST APIs.
"""
from __future__ import annotations

import asyncio
import base64
import json
import os
import statistics
import time
from collections import defaultdict, deque
from datetime import datetime, timezone
from typing import AsyncIterator, Deque, Dict, List, Literal, Optional

import httpx
import structlog
from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field

from app.agents.catalog import build_catalog
from app.agents.prompting import render_system_prompt
from app.agents.repo import AgentRepo
from app.agents.templates import DEMO_AGENT_ID, TEMPLATES
from app.config import get_models_config, get_secrets, ollama_host
from app.core.store import db, init_db

logger = structlog.get_logger(__name__)
router = APIRouter(prefix="/api")

# ── Rate limiting (in memory, per process) ────────────────────────────────────

_WINDOW_SECS = 600
_LIMITS = {"stt": 30, "tts": 40, "chat": 40}
_hits: Dict[str, Deque[float]] = defaultdict(deque)


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "")
    return forwarded.split(",")[0].strip() or (request.client.host if request.client else "unknown")


def _rate_limit(request: Request, bucket: str) -> None:
    now = time.monotonic()
    hits = _hits[f"{bucket}:{_client_ip(request)}"]
    while hits and now - hits[0] > _WINDOW_SECS:
        hits.popleft()
    if len(hits) >= _LIMITS[bucket]:
        raise HTTPException(status_code=429, detail="Playground limit reached — try again in a few minutes.")
    hits.append(now)


def _key(provider: str) -> str:
    key = get_secrets().key_for(provider)
    if not key:
        raise HTTPException(status_code=503, detail=f"{provider} isn't configured on this server.")
    return key


# ── Public reference data ─────────────────────────────────────────────────────

@router.get("/public/catalog")
async def public_catalog():
    """Providers, models and voices the Studio offers (no secrets)."""
    return await run_in_threadpool(build_catalog)


@router.get("/public/templates")
async def public_templates():
    """The starter templates (prompt, first message, tools, stack) — all public examples."""
    return {
        "templates": [
            {
                "id": t["id"],
                "name": t["name"],
                "description": t["description"],
                "category": t["category"],
                "config": t["config"].model_dump(mode="json"),
            }
            for t in TEMPLATES
        ]
    }


@router.get("/public/latency")
async def public_latency(limit: int = 50):
    """Median per-stage latency over the most recent calls (aggregates only)."""
    await init_db()
    cursor = (
        db().calls.find({"metrics.stages": {"$exists": True}}, {"metrics": 1})
        .sort("started_at", -1)
        .limit(max(1, min(limit, 200)))
    )
    stages: Dict[str, List[float]] = defaultdict(list)
    calls = 0
    async for doc in cursor:
        metrics = doc.get("metrics") or {}
        calls += 1
        if metrics.get("p50_ms") is not None:
            stages["user_to_bot"].append(metrics["p50_ms"])
        for name, value in (metrics.get("stages") or {}).items():
            if isinstance(value, (int, float)) and value > 0:  # 0 = stage skipped (typed input)
                stages[name].append(value)
    # The latest voice call's per-turn response times (numbers only, no transcript).
    latest = await db().calls.find_one(
        {"metrics.user_to_bot_ms.0": {"$exists": True}, "ended_at": {"$ne": None}},
        {"metrics": 1, "outcome": 1, "duration_secs": 1, "turn_count": 1, "started_at": 1},
        sort=[("started_at", -1)],
    )
    latest_call = None
    if latest:
        m = latest.get("metrics") or {}
        latest_call = {
            "turns_ms": [round(x) for x in m.get("user_to_bot_ms", [])],
            "stages_ms": {k: round(v) for k, v in (m.get("stages") or {}).items() if isinstance(v, (int, float)) and v > 0},
            "outcome": latest.get("outcome"),
            "duration_secs": latest.get("duration_secs"),
            "started_at": latest["started_at"].isoformat() if latest.get("started_at") else None,
        }
    return {
        "calls": calls,
        "median_ms": {k: round(statistics.median(v)) for k, v in stages.items() if v},
        "latest_call": latest_call,
    }


# ── Speech-to-text ────────────────────────────────────────────────────────────

_MAX_AUDIO_BYTES = 2_000_000  # ~60 s of 16 kHz mono WAV


@router.post("/playground/stt")
async def playground_stt(
    request: Request,
    audio: UploadFile = File(...),
    provider: Literal["deepgram", "sarvam"] = Form("deepgram"),
    language: str = Form("en-IN"),
):
    """Transcribe a short WAV recording. Returns the transcript and the API round-trip time."""
    _rate_limit(request, "stt")
    data = await audio.read()
    if not data or len(data) > _MAX_AUDIO_BYTES:
        raise HTTPException(status_code=413, detail="Recording must be under a minute.")
    started = time.perf_counter()
    async with httpx.AsyncClient(timeout=30) as client:
        if provider == "deepgram":
            model = "nova-3"
            params = {"model": model, "smart_format": "true", "language": "multi" if language == "multi" else language}
            r = await client.post(
                "https://api.deepgram.com/v1/listen",
                params=params,
                headers={"Authorization": f"Token {_key('deepgram')}", "Content-Type": "audio/wav"},
                content=data,
            )
            if r.status_code != 200:
                logger.warning("playground.stt_failed", provider=provider, status=r.status_code, body=r.text[:200])
                raise HTTPException(status_code=502, detail="Speech-to-text failed.")
            alt = r.json()["results"]["channels"][0]["alternatives"][0]
            transcript, confidence = alt.get("transcript", ""), alt.get("confidence")
        else:
            model = "saaras:v3"
            r = await client.post(
                "https://api.sarvam.ai/speech-to-text",
                headers={"api-subscription-key": _key("sarvam")},
                files={"file": ("audio.wav", data, "audio/wav")},
                data={"model": model, "language_code": "unknown" if language == "multi" else language},
            )
            if r.status_code != 200:
                logger.warning("playground.stt_failed", provider=provider, status=r.status_code, body=r.text[:200])
                raise HTTPException(status_code=502, detail="Speech-to-text failed.")
            body = r.json()
            transcript, confidence = body.get("transcript", ""), None
    return {
        "provider": provider,
        "model": model,
        "transcript": transcript,
        "confidence": confidence,
        "latency_ms": round((time.perf_counter() - started) * 1000),
    }


# ── Text-to-speech ────────────────────────────────────────────────────────────

class TTSIn(BaseModel):
    text: str = Field(min_length=1, max_length=280)
    provider: Literal["sarvam", "deepgram"] = "sarvam"
    voice: str = Field(default="", max_length=60)
    language: str = Field(default="en-IN", max_length=12)
    speed: float = Field(default=1.0, ge=0.5, le=2.0)


@router.post("/playground/tts")
async def playground_tts(body: TTSIn, request: Request):
    """Synthesize a short sentence; returns WAV audio with the latency in a header."""
    _rate_limit(request, "tts")
    started = time.perf_counter()
    async with httpx.AsyncClient(timeout=30) as client:
        if body.provider == "sarvam":
            r = await client.post(
                "https://api.sarvam.ai/text-to-speech",
                headers={"api-subscription-key": _key("sarvam")},
                json={
                    "text": body.text,
                    "target_language_code": body.language or "en-IN",
                    "speaker": body.voice or "priya",
                    "model": "bulbul:v3",
                    "speech_sample_rate": 24000,
                    "pace": body.speed,
                },
            )
            if r.status_code != 200 or not r.json().get("audios"):
                logger.warning("playground.tts_failed", provider="sarvam", status=r.status_code, body=r.text[:200])
                raise HTTPException(status_code=502, detail="Text-to-speech failed.")
            audio = base64.b64decode(r.json()["audios"][0])
        else:
            voice = body.voice if body.voice.startswith("aura") else "aura-2-thalia-en"
            r = await client.post(
                "https://api.deepgram.com/v1/speak",
                params={"model": voice, "encoding": "linear16", "container": "wav"},
                headers={"Authorization": f"Token {_key('deepgram')}"},
                json={"text": body.text},
            )
            if r.status_code != 200:
                logger.warning("playground.tts_failed", provider="deepgram", status=r.status_code, body=r.text[:200])
                raise HTTPException(status_code=502, detail="Text-to-speech failed.")
            audio = r.content
    latency = round((time.perf_counter() - started) * 1000)
    return Response(
        content=audio,
        media_type="audio/wav",
        headers={"X-Latency-Ms": str(latency), "Access-Control-Expose-Headers": "X-Latency-Ms"},
    )


# ── LLM ───────────────────────────────────────────────────────────────────────

class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=600)


class ChatIn(BaseModel):
    messages: List[ChatMessage] = Field(min_length=1, max_length=16)


def _openai_compatible(provider: str) -> tuple[str, Dict[str, str]]:
    """Base URL + headers for providers that speak the OpenAI chat API."""
    if provider == "ollama":
        headers = {}
        if os.getenv("OLLAMA_API_KEY"):
            headers["Authorization"] = f"Bearer {os.environ['OLLAMA_API_KEY']}"
        return f"{ollama_host()}/v1", headers
    if provider == "groq":
        return "https://api.groq.com/openai/v1", {"Authorization": f"Bearer {_key('groq')}"}
    if provider == "openai":
        return "https://api.openai.com/v1", {"Authorization": f"Bearer {_key('openai')}"}
    raise HTTPException(status_code=503, detail=f"The playground can't stream from {provider}.")


@router.post("/playground/chat")
async def playground_chat(body: ChatIn, request: Request):
    """Text chat with the demo agent (same prompt as the voice demo, no tools).
    Streams plain-text chunks as the model generates them."""
    _rate_limit(request, "chat")
    await init_db()
    agent = await AgentRepo.get(DEMO_AGENT_ID)
    if agent is None:
        raise HTTPException(status_code=503, detail="Demo agent unavailable.")
    config = agent.config
    provider = config.llm.provider
    model = config.llm.model or get_models_config().provider_config("llm", provider).get("model")
    base_url, headers = _openai_compatible(provider)
    payload = {
        "model": model,
        "stream": True,
        "max_tokens": 300,
        "messages": [{"role": "system", "content": render_system_prompt(config)}]
        + [m.model_dump() for m in body.messages],
    }
    if config.llm.reasoning_effort and provider in ("ollama", "groq"):
        payload["reasoning_effort"] = config.llm.reasoning_effort

    async def stream() -> AsyncIterator[bytes]:
        try:
            async with httpx.AsyncClient(timeout=60) as client:
                async with client.stream("POST", f"{base_url}/chat/completions", json=payload, headers=headers) as r:
                    if r.status_code != 200:
                        logger.warning("playground.chat_failed", status=r.status_code)
                        yield b"[The model is unavailable right now. Try again in a moment.]"
                        return
                    async for line in r.aiter_lines():
                        if not line.startswith("data:"):
                            continue
                        data = line[5:].strip()
                        if data == "[DONE]":
                            break
                        try:
                            delta = json.loads(data)["choices"][0]["delta"].get("content") or ""
                        except (ValueError, KeyError, IndexError):
                            continue
                        if delta:
                            yield delta.encode()
        except httpx.HTTPError as e:
            logger.warning("playground.chat_error", error=str(e))
            yield b"[The model is unavailable right now. Try again in a moment.]"

    return StreamingResponse(
        stream(),
        media_type="text/plain; charset=utf-8",
        headers={"X-Model": f"{provider}:{model}", "Access-Control-Expose-Headers": "X-Model", "Cache-Control": "no-cache"},
    )


# ── Live benchmark ────────────────────────────────────────────────────────────
# Times each provider this server has a key for, so the landing page compares
# real numbers instead of quoting vendors. Results are cached; a new run is
# allowed at most every few minutes (it spends real credits).

_BENCH_TTL_SECS = 300
_bench: Dict[str, object] = {"result": None, "at": 0.0}
_bench_lock = asyncio.Lock()
_BENCH_SENTENCE = "Sure, I can book that for you. Does Tuesday at ten work?"


def _median(values: List[float]) -> Optional[float]:
    return round(statistics.median(values)) if values else None


async def _time_llm(client: httpx.AsyncClient, provider: str, model: str, system_prompt: str) -> Dict[str, object]:
    """Time to first streamed token with the demo agent's real system prompt (median of 3)."""
    try:
        base_url, headers = _openai_compatible(provider)
    except HTTPException:
        return {"provider": provider, "model": model, "ok": False, "error": "no key"}
    samples: List[float] = []
    for question in ("What can you do?", "Do you have anything tomorrow morning?", "Thanks, that's all."):
        payload = {
            "model": model,
            "stream": True,
            "max_tokens": 300,  # room for gpt-oss's reasoning before the spoken reply starts
            "messages": [{"role": "system", "content": system_prompt}, {"role": "user", "content": question}],
        }
        if provider in ("ollama", "groq"):
            payload["reasoning_effort"] = "low"
        started = time.perf_counter()
        try:
            async with client.stream("POST", f"{base_url}/chat/completions", json=payload, headers=headers) as r:
                if r.status_code != 200:
                    return {"provider": provider, "model": model, "ok": False, "error": f"HTTP {r.status_code}"}
                async for line in r.aiter_lines():
                    if not line.startswith("data:") or line[5:].strip() == "[DONE]":
                        continue
                    try:
                        delta = json.loads(line[5:])["choices"][0]["delta"]
                    except (ValueError, KeyError, IndexError):
                        continue
                    if delta.get("content"):  # first spoken token (reasoning tokens aren't spoken)
                        samples.append((time.perf_counter() - started) * 1000)
                        break
        except httpx.HTTPError as e:
            return {"provider": provider, "model": model, "ok": False, "error": type(e).__name__}
    return {"provider": provider, "model": model, "ok": bool(samples), "ms": _median(samples), "runs": len(samples)}


async def _synthesize(client: httpx.AsyncClient, provider: str, voice: str) -> tuple[Optional[bytes], float]:
    started = time.perf_counter()
    if provider == "sarvam":
        r = await client.post(
            "https://api.sarvam.ai/text-to-speech",
            headers={"api-subscription-key": _key("sarvam")},
            json={"text": _BENCH_SENTENCE, "target_language_code": "en-IN", "speaker": voice, "model": "bulbul:v3", "speech_sample_rate": 16000},
        )
        audio = base64.b64decode(r.json()["audios"][0]) if r.status_code == 200 else None
    else:
        r = await client.post(
            "https://api.deepgram.com/v1/speak",
            params={"model": voice, "encoding": "linear16", "container": "wav", "sample_rate": 16000},
            headers={"Authorization": f"Token {_key('deepgram')}"},
            json={"text": _BENCH_SENTENCE},
        )
        audio = r.content if r.status_code == 200 else None
    return audio, (time.perf_counter() - started) * 1000


async def _time_tts(client: httpx.AsyncClient, provider: str, voice: str) -> tuple[Dict[str, object], Optional[bytes]]:
    samples, audio = [], None
    try:
        for _ in range(2):
            audio, ms = await _synthesize(client, provider, voice)
            if audio:
                samples.append(ms)
    except (HTTPException, httpx.HTTPError, KeyError, ValueError) as e:
        return {"provider": provider, "voice": voice, "ok": False, "error": type(e).__name__}, None
    return {"provider": provider, "voice": voice, "ok": bool(samples), "ms": _median(samples)}, audio


async def _time_stt(client: httpx.AsyncClient, provider: str, audio: bytes) -> Dict[str, object]:
    samples: List[float] = []
    transcript = ""
    try:
        for _ in range(2):
            started = time.perf_counter()
            if provider == "deepgram":
                r = await client.post(
                    "https://api.deepgram.com/v1/listen",
                    params={"model": "nova-3", "smart_format": "true"},
                    headers={"Authorization": f"Token {_key('deepgram')}", "Content-Type": "audio/wav"},
                    content=audio,
                )
                ok = r.status_code == 200
                transcript = r.json()["results"]["channels"][0]["alternatives"][0]["transcript"] if ok else ""
            else:
                r = await client.post(
                    "https://api.sarvam.ai/speech-to-text",
                    headers={"api-subscription-key": _key("sarvam")},
                    files={"file": ("audio.wav", audio, "audio/wav")},
                    data={"model": "saaras:v3", "language_code": "en-IN"},
                )
                ok = r.status_code == 200
                transcript = r.json().get("transcript", "") if ok else ""
            if ok:
                samples.append((time.perf_counter() - started) * 1000)
    except (HTTPException, httpx.HTTPError, KeyError, ValueError) as e:
        return {"provider": provider, "ok": False, "error": type(e).__name__}
    model = "nova-3" if provider == "deepgram" else "saaras:v3"
    return {"provider": provider, "model": model, "ok": bool(samples), "ms": _median(samples), "transcript": transcript}


async def _run_benchmark() -> Dict[str, object]:
    await init_db()
    agent = await AgentRepo.get(DEMO_AGENT_ID)
    system_prompt = render_system_prompt(agent.config) if agent else "You are a concise voice assistant."
    secrets = get_secrets()
    llm_targets = [
        (p, get_models_config().provider_config("llm", p).get("model"))
        for p in ("ollama", "groq", "openai")
        if secrets.has_key(p)
    ]
    tts_targets = [(p, v) for p, v in (("sarvam", "priya"), ("deepgram", "aura-2-thalia-en")) if secrets.has_key(p)]
    async with httpx.AsyncClient(timeout=40) as client:
        llm = await asyncio.gather(*(_time_llm(client, p, m, system_prompt) for p, m in llm_targets if m))
        tts_runs = await asyncio.gather(*(_time_tts(client, p, v) for p, v in tts_targets))
        sample = next((audio for _, audio in tts_runs if audio), None)
        stt_targets = [p for p in ("deepgram", "sarvam") if secrets.has_key(p)]
        stt = await asyncio.gather(*(_time_stt(client, p, sample) for p in stt_targets)) if sample else []
    return {
        "measured_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "sentence": _BENCH_SENTENCE,
        "llm": llm,
        "tts": [r for r, _ in tts_runs],
        "stt": list(stt),
        "method": {
            "llm": "Time to first streamed token with the demo agent's full system prompt; median of 3 questions.",
            "tts": "One-shot REST synthesis of the sentence above (whole clip); median of 2. Live calls stream, so first audio is sooner.",
            "stt": "One-shot REST transcription of that synthesized clip; median of 2.",
        },
    }


async def _load_saved_benchmark() -> None:
    """After a restart, show the last stored run instead of nothing."""
    if _bench["result"] is None:
        await init_db()
        saved = await db().meta.find_one({"_id": "benchmark"})
        if saved:
            _bench.update(result=saved["result"], at=0.0)  # shown, but stale: a new run is allowed


@router.get("/public/benchmark")
async def get_benchmark():
    """The latest benchmark run (null until someone runs one)."""
    await _load_saved_benchmark()
    age = time.monotonic() - float(_bench["at"]) if _bench["at"] else _BENCH_TTL_SECS
    return {"result": _bench["result"], "fresh_for_secs": max(0, round(_BENCH_TTL_SECS - age)) if _bench["result"] else 0}


@router.post("/public/benchmark")
async def run_benchmark(request: Request):
    """Run the benchmark now, unless a recent result exists (then return that)."""
    async with _bench_lock:
        await _load_saved_benchmark()
        if _bench["result"] and _bench["at"] and time.monotonic() - float(_bench["at"]) < _BENCH_TTL_SECS:
            return {"result": _bench["result"], "cached": True}
        _rate_limit(request, "chat")
        result = await _run_benchmark()
        _bench.update(result=result, at=time.monotonic())
        await db().meta.replace_one({"_id": "benchmark"}, {"_id": "benchmark", "result": result}, upsert=True)
        return {"result": result, "cached": False}
