"""The stack every template starts from: the fixed Hinglish stack
(config/models.yaml) with a template-chosen Azure voice."""
from __future__ import annotations

from typing import Any, Dict

from app.agents.schema import LLMConfig, STTConfig, TTSConfig


def default(voice: str = "hi-IN-AartiNeural", speed: float = 1.0) -> Dict[str, Any]:
    return dict(stt=STTConfig(), llm=LLMConfig(), tts=TTSConfig(voice=voice, speed=speed))
