"""
The simulated caller's voice: their lines as 16 kHz PCM, from Azure's hi-IN
voices when AZURE_SPEECH_KEY is set, else OpenAI's TTS.

A synthetic voice is cleaner and steadier than a caller on a phone, so a
voice test is an easier test of hearing and turn-taking than a real call.
"""
from __future__ import annotations

import asyncio
import os
import zlib
from typing import Optional
from xml.sax.saxutils import escape

import httpx
import numpy as np
import soxr

from app.agents.catalog import voice_ids
from app.config import get_secrets

RATE = 16000
OPENAI_RATE = 24000
RATE_LIMIT_WAITS = (5.0, 15.0, 30.0)
OPENAI_VOICES = ["alloy", "ash", "coral", "sage", "verse", "ballad"]
OPENAI_STYLE = (
    "You are an ordinary person from India on a phone call. Speak naturally and casually, "
    "Hindi with an Indian accent and English words the way Indians say them."
)


class SpeechUnavailable(Exception):
    """No provider to voice the caller."""


def provider() -> Optional[str]:
    secrets = get_secrets()
    if secrets.key_for("azure"):
        return "azure"
    if secrets.key_for("openai"):
        return "openai"
    return None


def pick_voice(seed: str, avoid: Optional[str] = None) -> str:
    """A caller voice for this scenario: the same one every run, never the agent's."""
    voices = [v for v in voice_ids() if v != avoid] if provider() == "azure" else OPENAI_VOICES
    return voices[zlib.crc32(seed.encode()) % len(voices)]


async def _azure(text: str, voice: str, client: httpx.AsyncClient) -> bytes:
    ssml = f"<speak version='1.0' xml:lang='hi-IN'><voice name='{voice}'>{escape(text)}</voice></speak>"
    return await azure_ssml(ssml, client)


async def azure_ssml(ssml: str, client: httpx.AsyncClient) -> bytes:
    """An SSML document spoken by Azure, as 16-bit mono PCM at 16 kHz. Waits
    out rate limits (the free tier allows 20 requests a minute)."""
    region = os.getenv("AZURE_SPEECH_REGION") or "centralindia"
    for wait in (*RATE_LIMIT_WAITS, None):
        r = await client.post(
            f"https://{region}.tts.speech.microsoft.com/cognitiveservices/v1",
            content=ssml.encode(),
            headers={
                "Ocp-Apim-Subscription-Key": get_secrets().key_for("azure") or "",
                "Content-Type": "application/ssml+xml",
                "X-Microsoft-OutputFormat": "raw-16khz-16bit-mono-pcm",
                "User-Agent": "conversa-voice-tests",
            },
        )
        if r.status_code != 429 or wait is None:
            break
        await asyncio.sleep(float(r.headers.get("Retry-After") or wait))
    if r.status_code != 200:
        raise SpeechUnavailable(f"Azure TTS returned HTTP {r.status_code}")
    return r.content


async def _openai(text: str, voice: str, client: httpx.AsyncClient) -> bytes:
    r = await client.post(
        "https://api.openai.com/v1/audio/speech",
        json={"model": "gpt-4o-mini-tts", "voice": voice, "input": text, "instructions": OPENAI_STYLE, "response_format": "pcm"},
        headers={"Authorization": f"Bearer {get_secrets().key_for('openai')}"},
    )
    if r.status_code != 200:
        raise SpeechUnavailable(f"OpenAI TTS returned HTTP {r.status_code}: {r.text[:160]}")
    pcm = np.frombuffer(r.content[: len(r.content) // 2 * 2], dtype=np.int16).astype(np.float32) / 32768.0
    return (np.clip(soxr.resample(pcm, OPENAI_RATE, RATE), -1, 1) * 32767).astype(np.int16).tobytes()


async def synthesize(text: str, voice: str) -> bytes:
    """`text` spoken in `voice`, as 16-bit mono PCM at 16 kHz."""
    which = provider()
    if which is None:
        raise SpeechUnavailable("Voice tests need AZURE_SPEECH_KEY or OPENAI_API_KEY for the caller's voice.")
    async with httpx.AsyncClient(timeout=30) as client:
        return await (_azure if which == "azure" else _openai)(text, voice, client)
