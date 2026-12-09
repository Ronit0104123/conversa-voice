"""
The voice stack, as the Studio shows it (GET /api/catalog).

Conversa builds Hinglish agents on one fixed stack; the only choice an agent
makes here is the Bulbul voice. `key_present` comes from the environment, so
the Studio can warn before a call falls back to the mock. No secrets appear here.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from app.config import get_models_config, get_secrets

# Bulbul v3 voices the API accepts (checked against the live API).
_FEMALE = ["ritu", "priya", "neha", "pooja", "simran", "kavya", "ishita", "shreya", "roopa"]
_MALE = ["shubh", "aditya", "rahul", "rohan", "amit", "dev", "ratan", "varun", "manan", "sumit",
         "kabir", "aayan", "ashutosh", "advait"]

VOICES: List[Dict[str, Any]] = [
    *({"id": v, "label": v.title(), "gender": "female"} for v in _FEMALE),
    *({"id": v, "label": v.title(), "gender": "male"} for v in _MALE),
]

_STACK = {
    "stt": {"id": "sarvam", "label": "Sarvam Saaras", "model_label": "Saaras v4 (codemix)",
            "notes": "Transcribes Hindi, English and Hinglish as spoken, in one stream."},
    "llm": {"id": "openai", "label": "OpenAI", "model_label": "GPT-4.1 mini",
            "notes": "Fast first token and reliable tool calls."},
    "tts": {"id": "sarvam", "label": "Sarvam Bulbul", "model_label": "Bulbul v3",
            "notes": "Indian voices that read Hindi and English alike."},
}


def _entry(service: str) -> Dict[str, Any]:
    base = _STACK[service]
    cfg = get_models_config().provider_config(service, base["id"]) or {}
    out = {**base, "model": cfg.get("model"), "key_present": get_secrets().has_key(base["id"])}
    if service == "tts":
        out["voices"] = VOICES
        out["default_voice"] = cfg.get("voice")
    return out


def voice_ids() -> List[str]:
    return [v["id"] for v in VOICES]


def voice_gender(voice: Optional[str]) -> Optional[str]:
    """"female" / "male" for a Bulbul voice (the stack default if unset)."""
    voice = voice or (get_models_config().provider_config("tts", "sarvam") or {}).get("voice")
    return next((v["gender"] for v in VOICES if v["id"] == voice), None)


def build_catalog() -> Dict[str, Dict[str, Any]]:
    """The stack, evaluated now (key presence can change at runtime)."""
    return {service: _entry(service) for service in ("stt", "llm", "tts")}
