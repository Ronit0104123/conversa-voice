"""
The voice stack, as the Studio shows it (GET /api/catalog).

Conversa builds Hinglish agents on one fixed stack; the only choice an agent
makes here is the Azure voice. `key_present` comes from the environment, so
the Studio can warn before a call falls back to the mock. No secrets appear here.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from app.config import get_models_config, get_secrets

# Azure Neural hi-IN voices. They read Devanagari Hindi and Latin-script
# English words alike, which is how the agent writes Hinglish replies.
_FEMALE = ["Swara", "Aarti", "Ananya", "Kavya"]
_MALE = ["Madhur", "Arjun", "Aarav", "Kunal", "Rehaan"]

VOICES: List[Dict[str, Any]] = [
    *({"id": f"hi-IN-{v}Neural", "label": v, "gender": "female"} for v in _FEMALE),
    *({"id": f"hi-IN-{v}Neural", "label": v, "gender": "male"} for v in _MALE),
]

# Sarvam Bulbul voices agents were saved with before the switch to Azure.
_BULBUL = {
    "female": {"ritu", "priya", "neha", "pooja", "simran", "kavya", "ishita", "shreya", "roopa"},
    "male": {"shubh", "aditya", "rahul", "rohan", "amit", "dev", "ratan", "varun", "manan", "sumit",
             "kabir", "aayan", "ashutosh", "advait"},
}

_STACK = {
    "stt": {"id": "deepgram", "label": "Deepgram", "model_label": "Nova-3 (Hindi)",
            "notes": "Streams Hindi with English mixed in, as spoken."},
    "llm": {"id": "openai", "label": "OpenAI", "model_label": "GPT-4.1 mini",
            "notes": "Fast first token and reliable tool calls."},
    "tts": {"id": "azure", "label": "Azure Speech", "model_label": "Neural (hi-IN)",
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


def default_voice() -> str:
    return (get_models_config().provider_config("tts", "azure") or {}).get("voice") or VOICES[0]["id"]


def azure_voice(voice: str) -> str:
    """A Bulbul voice saved before the switch becomes the first Azure voice
    of its gender; anything else is left for validation to judge."""
    for gender, names in _BULBUL.items():
        if voice.lower() in names:
            return next(v["id"] for v in VOICES if v["gender"] == gender)
    return voice


def voice_gender(voice: Optional[str]) -> Optional[str]:
    """"female" / "male" for a voice (the stack default if unset)."""
    voice = voice or default_voice()
    return next((v["gender"] for v in VOICES if v["id"] == voice), None)


def build_catalog() -> Dict[str, Dict[str, Any]]:
    """The stack, evaluated now (key presence can change at runtime)."""
    return {service: _entry(service) for service in ("stt", "llm", "tts")}
