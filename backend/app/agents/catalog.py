"""
Provider catalog for the Studio's model pickers (GET /api/catalog).

A curated list of every STT / LLM / TTS provider app/services.py can build,
with models, voices, languages and short honest notes on cost and latency.
Defaults come from config/models.yaml, and `key_present` from the environment,
so the Studio can warn before an agent silently falls back to the mock.
No keys or secrets ever appear here.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from app.config import get_models_config, get_secrets


def _models(*pairs: tuple[str, str]) -> List[Dict[str, str]]:
    return [{"id": i, "label": label} for i, label in pairs]


def _voices(language: str, female: List[str], male: List[str], extra: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    out = [{"id": v, "label": v.title(), "language": language, "gender": "female"} for v in female]
    out += [{"id": v, "label": v.title(), "language": language, "gender": "male"} for v in male]
    out += [{"id": v, "label": v.title(), "language": language} for v in extra or []]
    return sorted(out, key=lambda v: v["id"])


def _aura(voice: str, gender: str) -> Dict[str, Any]:
    name = voice.removeprefix("aura-2-").removesuffix("-en")
    return {"id": voice, "label": name.title(), "language": "en", "gender": gender}


_INDIAN_LANGUAGES = [
    "en-IN", "hi-IN", "bn-IN", "gu-IN", "kn-IN", "ml-IN", "mr-IN", "od-IN", "pa-IN", "ta-IN", "te-IN",
]

# ── Speech-to-text ────────────────────────────────────────────────────────────
_STT: List[Dict[str, Any]] = [
    {
        "id": "deepgram_flux",
        "label": "Deepgram Flux",
        "free_tier": "$200 free credit on signup, no card needed.",
        "latency": "Fast; detects end of turn itself (Deepgram quotes under 300 ms median).",
        "notes": "Conversational STT with built-in turn detection. English only. Most accurate in our tests, including Indian accents.",
        "models": _models(("flux-general-en", "Flux (English)")),
        "languages": ["en"],
        "owns_turn_detection": True,
    },
    {
        "id": "deepgram",
        "label": "Deepgram Nova-3",
        "free_tier": "$200 free credit on signup (shared with Flux).",
        "latency": "Fast streaming transcripts; turn detection by Smart Turn or silence.",
        "notes": "General streaming STT with many languages and multilingual code-switching (language \"multi\").",
        "models": _models(("nova-3", "Nova-3"), ("nova-2", "Nova-2")),
        "languages": ["en", "en-US", "en-GB", "en-IN", "en-AU", "multi", "hi", "es", "fr", "de", "it", "pt", "nl", "ja", "ko"],
        "owns_turn_detection": False,
    },
    {
        "id": "sarvam",
        "label": "Sarvam Saaras",
        "free_tier": "Free starter credits on signup.",
        "latency": "Low latency from India-hosted servers; turn detection by Smart Turn or silence.",
        "notes": "Best choice for Hindi and other Indian languages, and Hinglish code-mixing. Use \"auto\" to detect the language.",
        "models": _models(("saaras:v3-realtime", "Saaras v3 (realtime)"), ("saaras:v4", "Saaras v4")),
        "languages": ["auto", *_INDIAN_LANGUAGES],
        "owns_turn_detection": False,
    },
]

# ── Language models ───────────────────────────────────────────────────────────
_LLM: List[Dict[str, Any]] = [
    {
        "id": "ollama",
        "label": "Ollama Cloud",
        "free_tier": "Free tier for -cloud models through the Ollama app (run `ollama signin`).",
        "latency": "~0.6 s to first token for gpt-oss 120B.",
        "notes": "Open-weight models hosted by Ollama, proxied by the local Ollama app. Supports tool calling.",
        "models": _models(
            ("gpt-oss:120b-cloud", "gpt-oss 120B"),
            ("gpt-oss:20b-cloud", "gpt-oss 20B"),
            ("deepseek-v3.1:671b-cloud", "DeepSeek V3.1"),
            ("qwen3-coder:480b-cloud", "Qwen3 Coder 480B"),
        ),
    },
    {
        "id": "groq",
        "label": "Groq",
        "free_tier": "Free tier allows only ~8k tokens per minute, too little to sustain a call; use the paid tier.",
        "latency": "Very fast first token; the quickest hosted option for open models.",
        "notes": "Very fast inference for open models; pay-as-you-go pricing is low per call.",
        "models": _models(
            ("openai/gpt-oss-120b", "gpt-oss 120B"),
            ("openai/gpt-oss-20b", "gpt-oss 20B"),
            ("llama-3.3-70b-versatile", "Llama 3.3 70B"),
            ("llama-3.1-8b-instant", "Llama 3.1 8B (instant)"),
        ),
    },
    {
        "id": "anthropic",
        "label": "Anthropic Claude",
        "free_tier": "Paid only. Haiku 4.5 costs $1 / $5 per million input / output tokens.",
        "latency": "Haiku is quick to first token; Sonnet is slower but stronger at multi-step tool use.",
        "notes": "Reliable instruction following and tool use. Prompt caching is on, which cuts cost on long prompts.",
        "models": _models(
            ("claude-haiku-4-5", "Claude Haiku 4.5"),
            ("claude-sonnet-5-5", "Claude Sonnet 5.5"),
        ),
    },
    {
        "id": "openai",
        "label": "OpenAI",
        "free_tier": "Paid only.",
        "latency": "Mini models are quick to first token; larger models are slower.",
        "notes": "Strong general models with dependable tool calling.",
        "models": _models(
            ("gpt-4.1", "GPT-4.1"),
            ("gpt-4.1-mini", "GPT-4.1 mini"),
            ("gpt-4o-mini", "GPT-4o mini"),
        ),
    },
    {
        "id": "google",
        "label": "Google Gemini",
        "free_tier": "Free tier with per-minute rate limits; fine for testing.",
        "latency": "Flash models are quick to first token.",
        "notes": "Fast, inexpensive Flash models with good multilingual coverage.",
        "models": _models(
            ("gemini-3.6-flash", "Gemini 3.6 Flash"),
            ("gemini-2.5-flash", "Gemini 2.5 Flash"),
            ("gemini-2.5-flash-lite", "Gemini 2.5 Flash-Lite"),
        ),
    },
]

# ── Text-to-speech ────────────────────────────────────────────────────────────
_SARVAM_FEMALE = ["ritu", "priya", "neha", "pooja", "simran", "kavya", "ishita", "shreya", "roopa", "amelia", "sophia"]
_SARVAM_MALE = ["aditya", "rahul", "rohan", "amit", "dev", "ratan", "varun", "manan", "sumit", "kabir",
                "aayan", "shubh", "ashutosh", "advait"]

_TTS: List[Dict[str, Any]] = [
    {
        "id": "sarvam",
        "label": "Sarvam Bulbul",
        "free_tier": "Free starter credits on signup.",
        "latency": "Low latency, especially for callers in India (India-hosted servers).",
        "notes": "Natural Indian-English and Indian-language voices.",
        "models": _models(("bulbul:v3", "Bulbul v3")),
        "voices": _voices("en-IN", _SARVAM_FEMALE, _SARVAM_MALE),
        "languages": _INDIAN_LANGUAGES,
    },
    {
        "id": "deepgram_flux",
        "label": "Deepgram Flux TTS",
        "free_tier": "Uses the same $200 Deepgram signup credit as STT.",
        "latency": "Low; streams LLM tokens directly and keeps prosody across a turn.",
        "notes": "Conversational English voices built for real-time agents.",
        "models": [],
        "voices": [
            {"id": "flux-heather-en", "label": "Heather", "language": "en", "gender": "female"},
            {"id": "flux-alexis-en", "label": "Alexis", "language": "en"},
        ],
        "languages": ["en"],
    },
    {
        "id": "deepgram",
        "label": "Deepgram Aura-2",
        "free_tier": "Uses the same $200 Deepgram signup credit as STT.",
        "latency": "Low latency to first audio.",
        "notes": "Inexpensive per character; clear English voices. The voice id is also the model.",
        "models": [],
        "voices": [
            _aura("aura-2-thalia-en", "female"),
            _aura("aura-2-helena-en", "female"),
            _aura("aura-2-andromeda-en", "female"),
            _aura("aura-2-asteria-en", "female"),
            _aura("aura-2-athena-en", "female"),
            _aura("aura-2-luna-en", "female"),
            _aura("aura-2-harmonia-en", "female"),
            _aura("aura-2-apollo-en", "male"),
            _aura("aura-2-orion-en", "male"),
            _aura("aura-2-hermes-en", "male"),
        ],
        "languages": ["en"],
    },
    {
        "id": "cartesia",
        "label": "Cartesia Sonic",
        "free_tier": "Small free monthly credit; paid plans for production.",
        "latency": "Among the fastest to first audio.",
        "notes": "Very low latency, expressive voices. Paste a voice id from the Cartesia voice library.",
        "models": _models(("sonic-3.6", "Sonic 3.6")),
        "voices": [],
        "languages": ["en", "hi", "es", "fr", "de", "pt", "it", "ja", "ko", "zh"],
    },
    {
        "id": "elevenlabs",
        "label": "ElevenLabs",
        "free_tier": "Free monthly character allowance; paid plans for production.",
        "latency": "Flash v2.5 is built for real-time use; Multilingual v2 is slower.",
        "notes": "Large voice library and voice cloning. Paste a voice id from your ElevenLabs account.",
        "models": _models(
            ("eleven_flash_v2_5", "Flash v2.5"),
            ("eleven_turbo_v2_5", "Turbo v2.5"),
            ("eleven_multilingual_v2", "Multilingual v2"),
        ),
        "voices": [],
        "languages": ["en", "hi", "es", "fr", "de", "pt", "it", "ja", "ko", "zh"],
    },
    {
        "id": "inworld",
        "label": "Inworld TTS",
        "free_tier": "Free trial credits; low per-character price.",
        "latency": "Low latency to first audio.",
        "notes": "Expressive voices at a low price. Voice is a name from the Inworld library, e.g. Ashley.",
        "models": _models(("inworld-tts-2", "Inworld TTS 2")),
        "voices": [],
        "languages": ["en", "es", "fr", "de", "it", "pt", "ja", "ko", "zh", "hi"],
    },
]


def _with_defaults(service: str, entry: Dict[str, Any]) -> Dict[str, Any]:
    """Copy of `entry` + key_present and the models.yaml defaults."""
    cfg = get_models_config().provider_config(service, entry["id"]) or {}
    out = {**entry, "key_present": get_secrets().has_key(entry["id"])}
    out["models"] = list(entry.get("models", []))
    out["default_model"] = cfg.get("model")
    if out["default_model"] and not any(m["id"] == out["default_model"] for m in out["models"]):
        out["models"].insert(0, {"id": out["default_model"], "label": out["default_model"]})
    out.setdefault("languages", [])
    if service == "tts":
        out["voices"] = list(entry.get("voices", []))
        default_voice = cfg.get("voice") or cfg.get("voice_id")
        if entry["id"] == "inworld":
            default_voice = default_voice or "Ashley"
        out["default_voice"] = default_voice
        if default_voice and not any(v["id"] == default_voice for v in out["voices"]):
            out["voices"].insert(0, {"id": default_voice, "label": f"Default ({default_voice})"})
    if cfg.get("language") and cfg["language"] not in out["languages"]:
        out["languages"] = [cfg["language"], *out["languages"]]
    out["default_language"] = cfg.get("language")
    return out


def provider_ids(service: str) -> List[str]:
    return [e["id"] for e in {"stt": _STT, "llm": _LLM, "tts": _TTS}[service]]


def build_catalog() -> Dict[str, List[Dict[str, Any]]]:
    """The full catalog, evaluated now (key presence can change at runtime)."""
    return {
        "stt": [_with_defaults("stt", e) for e in _STT],
        "llm": [_with_defaults("llm", e) for e in _LLM],
        "tts": [_with_defaults("tts", e) for e in _TTS],
    }
