"""Provider stacks the templates start from."""
from __future__ import annotations

from typing import Any, Dict

from app.agents.schema import LLMConfig, STTConfig, TTSConfig

LLM = LLMConfig(provider="ollama", model="gpt-oss:120b-cloud", reasoning_effort="low")


def english() -> Dict[str, Any]:
    """Free default: Deepgram Flux (detects end of turn) + gpt-oss + Sarvam's Indian-English voice."""
    return dict(
        stt=STTConfig(provider="deepgram_flux", model="flux-general-en"),
        llm=LLM.model_copy(),
        tts=TTSConfig(provider="sarvam", model="bulbul:v3", voice="priya", language="en-IN"),
    )


def hinglish(voice: str = "ritu") -> Dict[str, Any]:
    """Hindi/English code-mixed calls: Sarvam both ways. codemix keeps English
    words in Latin script, which is how the LLM sees and writes them."""
    return dict(
        stt=STTConfig(provider="sarvam", model="saaras:v3-realtime", language="hi-IN", mode="codemix"),
        llm=LLM.model_copy(),
        tts=TTSConfig(provider="sarvam", model="bulbul:v3", voice=voice, language="hi-IN"),
    )
