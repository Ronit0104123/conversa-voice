"""The stack every template starts from: the fixed Hinglish stack
(config/models.yaml) with a template-chosen Bulbul voice."""
from __future__ import annotations

from typing import Any, Dict

from app.agents.schema import LLMConfig, STTConfig, TTSConfig


def default(voice: str = "priya", speed: float = 1.1) -> Dict[str, Any]:
    # 1.1: callers found Bulbul's default pace slow.
    return dict(stt=STTConfig(), llm=LLMConfig(), tts=TTSConfig(voice=voice, speed=speed))
