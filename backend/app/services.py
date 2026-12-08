"""
Conversa — service factory.

Builds the Pipecat STT / LLM / TTS services for one call from the agent's
config. This is the ONLY place where provider-specific Pipecat imports happen.

Settings = config/models.yaml provider defaults, overridden by whatever the
agent sets (model, language, keyterms, voice, speed, temperature, …).

Mode resolution (config.provider_mode): `auto` uses a live provider when its
API key is present and falls back to the mock otherwise, so a call always
starts; `live` with a missing key is a hard error. What actually ran is
recorded on the call (BuiltServices.record_stack).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, TypeVar

import structlog
from pipecat.processors.frame_processor import FrameProcessor

from app.agents.schema import AgentConfig, LLMConfig, STTConfig, TTSConfig, TurnTakingConfig
from app.config import get_app_config, get_models_config, get_secrets, ollama_host, provider_mode
from app.mock.llm import MockLLMService
from app.mock.stt import MockSTTService
from app.mock.tts import MockTTSService

logger = structlog.get_logger(__name__)
T = TypeVar("T")

# STT providers that decide end of turn themselves.
TURN_DETECTING_STT = {"deepgram_flux"}


@dataclass
class ServiceChoice:
    """What one service actually runs on (for the call record and the browser)."""

    provider: str  # the provider used ("mock" when it fell back)
    requested: str  # the provider the agent asked for
    model: Optional[str] = None
    voice: Optional[str] = None
    mode: str = "live"  # live | mock


@dataclass
class BuiltServices:
    stt: FrameProcessor
    llm: FrameProcessor
    tts: FrameProcessor
    # True when the STT does its own end-of-turn detection (Deepgram Flux).
    stt_owns_turns: bool
    choices: Dict[str, ServiceChoice] = field(default_factory=dict)

    @property
    def llm_is_mock(self) -> bool:
        return isinstance(self.llm, MockLLMService)

    @property
    def stt_name(self) -> str:
        return self.choices["stt"].provider

    @property
    def llm_name(self) -> str:
        return self.choices["llm"].provider

    @property
    def tts_name(self) -> str:
        return self.choices["tts"].provider

    @property
    def llm_model(self) -> Optional[str]:
        return self.choices["llm"].model

    def record_stack(self) -> Dict[str, Any]:
        """Flat stack stored on the call row: {mode, stt, stt_model, llm, …}."""
        modes = {c.mode for c in self.choices.values()}
        out: Dict[str, Any] = {"mode": modes.pop() if len(modes) == 1 else "mixed"}
        for service, c in self.choices.items():
            out[service] = c.provider
            out[f"{service}_model"] = c.model
            if c.voice:
                out[f"{service}_voice"] = c.voice
            if c.provider != c.requested:
                out[f"{service}_requested"] = c.requested
        return out

    def session_stack(self) -> Dict[str, Any]:
        """Nested stack for the browser: {stt: {provider, model, mode, …}, …, live}."""
        out: Dict[str, Any] = {
            service: {
                "provider": c.provider,
                "configured_provider": c.requested,
                "model": c.model,
                **({"voice": c.voice} if c.voice else {}),
                "mode": c.mode,
            }
            for service, c in self.choices.items()
        }
        out["live"] = all(c.mode == "live" for c in self.choices.values())
        return out


def _key(provider: str) -> str:
    key = get_secrets().key_for(provider)
    if not key:
        raise RuntimeError(f"Live mode requested for '{provider}' but its API key is not set in .env")
    return key


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _defaults(service: str, provider: str) -> Dict[str, Any]:
    return dict(get_models_config().provider_config(service, provider) or {})


# ── STT ───────────────────────────────────────────────────────────────────────

def stt_settings(cfg: STTConfig, turns: TurnTakingConfig) -> Dict[str, Any]:
    """models.yaml defaults for the agent's STT provider + the agent's overrides."""
    merged = _defaults("stt", cfg.provider)
    if cfg.model:
        merged["model"] = cfg.model
    if cfg.language:
        merged["language"] = cfg.language
    if cfg.mode:
        merged["mode"] = cfg.mode
    merged["keyterms"] = [t.strip() for t in cfg.keyterms if t and t.strip()]
    if cfg.provider == "deepgram_flux":
        merged["eot_threshold"] = turns.eot_threshold
        merged["eot_timeout_ms"] = turns.eot_timeout_ms
        merged["should_interrupt"] = turns.interruptions_enabled
    return merged


def _flux_language_hints(language: Optional[str]) -> Optional[list]:
    """Flux takes language hints (multilingual model only), as Pipecat Languages."""
    if not language or language in ("multi", "auto"):
        return None
    from pipecat.transcriptions.language import Language

    try:
        return [Language(language)]
    except ValueError:
        return None


def build_stt(provider: str, cfg: Dict[str, Any]) -> tuple[FrameProcessor, bool]:
    keyterms: List[str] = cfg.get("keyterms") or []
    if provider == "deepgram_flux":
        from pipecat.services.deepgram.flux.stt import DeepgramFluxSTTService

        settings: Dict[str, Any] = dict(model=cfg.get("model") or "flux-general-en", keyterm=keyterms)
        for k in ("eot_threshold", "eot_timeout_ms"):
            if cfg.get(k) is not None:
                settings[k] = cfg[k]
        if settings["model"] == "flux-general-multi" and (hints := _flux_language_hints(cfg.get("language"))):
            settings["language_hints"] = hints
        return (
            DeepgramFluxSTTService(
                api_key=_key(provider),
                settings=DeepgramFluxSTTService.Settings(**settings),
                # No eager end of turn: speculative replies to callers who pause
                # mid-sentence stack up into double answers.
                enable_eager_end_of_turn=False,
                should_interrupt=bool(cfg.get("should_interrupt", True)),
                mip_opt_out=True,
            ),
            True,
        )
    if provider == "deepgram":
        from pipecat.services.deepgram.stt import DeepgramSTTService

        settings = dict(model=cfg.get("model") or "nova-3", language=cfg.get("language") or "en-US", smart_format=True)
        if keyterms:
            settings["keyterm"] = keyterms
        return DeepgramSTTService(api_key=_key(provider), settings=DeepgramSTTService.Settings(**settings)), False
    if provider == "sarvam":
        from pipecat.services.sarvam.stt import SarvamRealtimeSTTService

        # Manual endpointing: our VAD + turn detection decide when the caller has
        # finished, and Sarvam transcribes the whole utterance in one piece
        # (its own server-side VAD split sentences and dropped words at the cuts).
        settings = dict(
            model=cfg.get("model") or "saaras:v3-realtime",
            language_code=cfg.get("language") or "en-IN",
            stream_type=cfg.get("stream_type", "balanced"),
        )
        if cfg.get("mode"):
            settings["mode"] = cfg["mode"]
        if keyterms:
            settings["prompt"] = f"Words likely to come up: {', '.join(keyterms)}."
        return (
            SarvamRealtimeSTTService(
                api_key=_key(provider),
                endpointing="manual",
                prefix_padding_ms=int(cfg.get("prefix_padding_ms", 300)),
                settings=SarvamRealtimeSTTService.Settings(**settings),
            ),
            False,
        )
    raise ValueError(f"Unsupported STT provider: {provider}")


# ── LLM ───────────────────────────────────────────────────────────────────────

# Models that accept a reasoning_effort parameter (others reject it).
_REASONING_MODEL = re.compile(r"(gpt-oss|^o\d|/o\d|gpt-5)", re.I)


def llm_settings(cfg: LLMConfig) -> Dict[str, Any]:
    merged = _defaults("llm", cfg.provider)
    if cfg.model:
        merged["model"] = cfg.model
    merged["max_tokens"] = cfg.max_tokens
    if cfg.temperature is not None:
        merged["temperature"] = cfg.temperature
    if cfg.reasoning_effort:
        merged["reasoning_effort"] = cfg.reasoning_effort
    if not _REASONING_MODEL.search(str(merged.get("model") or "")):
        merged.pop("reasoning_effort", None)
    return merged


def build_llm(provider: str, cfg: Dict[str, Any], system_instruction: str) -> FrameProcessor:
    max_tokens = int(cfg.get("max_tokens", 400))
    temperature = float(cfg["temperature"]) if cfg.get("temperature") is not None else None
    effort = cfg.get("reasoning_effort")
    if provider in ("ollama", "groq", "openai"):
        if provider == "ollama":
            from pipecat.services.ollama.llm import OLLamaLLMService as Service

            kwargs: Dict[str, Any] = {"base_url": f"{ollama_host()}/v1"}
            default_model = "gpt-oss:120b-cloud"
        elif provider == "groq":
            from pipecat.services.groq.llm import GroqLLMService as Service

            kwargs = {"api_key": _key(provider)}
            default_model = "openai/gpt-oss-120b"
        else:
            from pipecat.services.openai.llm import OpenAILLMService as Service

            kwargs = {"api_key": _key(provider)}
            default_model = "gpt-4.1"
        settings: Dict[str, Any] = dict(
            model=cfg.get("model") or default_model,
            max_completion_tokens=max_tokens,
            system_instruction=system_instruction,
        )
        if temperature is not None:
            settings["temperature"] = temperature
        if effort:
            if provider == "groq":
                settings["reasoning_effort"] = effort
            else:
                settings["extra"] = {"reasoning_effort": effort}
        return Service(settings=Service.Settings(**settings), **kwargs)
    if provider in ("anthropic", "anthropic_sonnet"):
        from pipecat.services.anthropic.llm import AnthropicLLMService

        settings = dict(
            model=cfg.get("model") or "claude-haiku-4-5",
            max_tokens=max_tokens,
            enable_prompt_caching=bool(cfg.get("enable_prompt_caching", True)),
            system_instruction=system_instruction,
        )
        if temperature is not None:
            settings["temperature"] = temperature
        return AnthropicLLMService(
            api_key=_key(provider), settings=AnthropicLLMService.Settings(**settings), retry_on_timeout=True
        )
    if provider == "google":
        from pipecat.services.google.llm import GoogleLLMService

        settings = dict(
            model=cfg.get("model") or "gemini-3.6-flash", max_tokens=max_tokens, system_instruction=system_instruction
        )
        if temperature is not None:
            settings["temperature"] = temperature
        return GoogleLLMService(api_key=_key(provider), settings=GoogleLLMService.Settings(**settings))
    raise ValueError(f"Unsupported LLM provider: {provider}")


# ── TTS ───────────────────────────────────────────────────────────────────────

def tts_settings(cfg: TTSConfig) -> Dict[str, Any]:
    merged = _defaults("tts", cfg.provider)
    if "voice_id" in merged and "voice" not in merged:
        merged["voice"] = merged.pop("voice_id")
    if cfg.model:
        merged["model"] = cfg.model
    if cfg.voice:
        merged["voice"] = cfg.voice
    if cfg.language:
        merged["language"] = cfg.language
    merged["speed"] = cfg.speed
    return merged


def build_tts(provider: str, cfg: Dict[str, Any]) -> FrameProcessor:
    speed = float(cfg.get("speed") or 1.0)
    custom_speed = abs(speed - 1.0) > 1e-6  # only send a speed the agent changed
    voice = cfg.get("voice")
    if provider == "sarvam":
        from pipecat.services.sarvam.tts import SarvamTTSService

        settings: Dict[str, Any] = dict(model=cfg.get("model") or "bulbul:v3", language=cfg.get("language") or "en-IN")
        if voice:
            settings["voice"] = voice
        if custom_speed:
            settings["pace"] = _clamp(speed, 0.5, 2.0)
        return SarvamTTSService(api_key=_key(provider), settings=SarvamTTSService.Settings(**settings))
    if provider == "deepgram_flux":
        from pipecat.services.deepgram.flux.tts import DeepgramFluxTTSService
        from pipecat.services.tts_service import TextAggregationMode

        settings = dict(voice=voice or "flux-heather-en")
        if custom_speed:
            settings["speed"] = round(_clamp(speed, 0.5, 1.5) / 0.05) * 0.05  # Flux steps of 0.05
        return DeepgramFluxTTSService(
            api_key=_key(provider),
            mip_opt_out=True,
            # Whole sentences give smooth, natural prosody; raw token streaming
            # sounds choppy when the LLM streams in bursts.
            text_aggregation_mode=TextAggregationMode.SENTENCE
            if cfg.get("aggregation", "sentence") == "sentence"
            else TextAggregationMode.TOKEN,
            settings=DeepgramFluxTTSService.Settings(**settings),
        )
    if provider == "deepgram":
        from pipecat.services.deepgram.tts import DeepgramTTSService

        settings = dict(voice=voice or "aura-2-thalia-en")
        if custom_speed:
            settings["speed"] = _clamp(speed, 0.7, 1.5)
        return DeepgramTTSService(api_key=_key(provider), settings=DeepgramTTSService.Settings(**settings))
    if provider == "cartesia":
        from pipecat.services.cartesia.tts import CartesiaTTSService, GenerationConfig

        return CartesiaTTSService(
            api_key=_key(provider),
            settings=CartesiaTTSService.Settings(
                voice=voice,
                model=cfg.get("model") or "sonic-3.6",
                language=cfg.get("language") or "en",
                generation_config=GenerationConfig(speed=_clamp(speed, 0.6, 1.5)),
            ),
        )
    if provider == "elevenlabs":
        from pipecat.services.elevenlabs.tts import ElevenLabsTTSService

        settings = dict(voice=voice, model=cfg.get("model") or "eleven_flash_v2_5")
        if custom_speed:
            settings["speed"] = _clamp(speed, 0.7, 1.2)
        return ElevenLabsTTSService(api_key=_key(provider), settings=ElevenLabsTTSService.Settings(**settings))
    if provider == "inworld":
        from pipecat.services.inworld.tts import InworldTTSService

        settings = dict(voice=voice or "Ashley", model=cfg.get("model") or "inworld-tts-2")
        if custom_speed:
            settings["speaking_rate"] = _clamp(speed, 0.5, 1.5)
        return InworldTTSService(api_key=_key(provider), settings=InworldTTSService.Settings(**settings))
    raise ValueError(f"Unsupported TTS provider: {provider}")


# ── Assembly ──────────────────────────────────────────────────────────────────

def _mock_stt(scripted: bool) -> FrameProcessor:
    mock = _defaults("stt", "mock")
    return MockSTTService(
        phrases=mock.get("canned_phrases"),
        fake_delay_ms=mock.get("fake_delay_ms", 250),
        interim_count=mock.get("interim_count", 3),
        # With a real LLM, never invent caller speech: typed messages are the input.
        scripted=scripted,
    )


def _mock_llm() -> FrameProcessor:
    mock = _defaults("llm", "mock")
    return MockLLMService(fake_ttfb_ms=mock.get("fake_ttfb_ms", 350), tokens_per_second=mock.get("tokens_per_second", 45))


def _mock_tts() -> FrameProcessor:
    mock = _defaults("tts", "mock")
    return MockTTSService(
        fake_ttfb_ms=mock.get("fake_ttfb_ms", 90),
        chunk_duration_ms=mock.get("chunk_duration_ms", 20),
        sample_rate=mock.get("sample_rate", 24000),
        channels=mock.get("channels", 1),
    )


def _live(service: str, provider: str, build: Callable[[], T]) -> Optional[T]:
    """Build a live service, or None to use the mock.

    Mock when the provider has no key (auto mode), or when its Pipecat extra
    isn't installed (auto mode; e.g. `pipecat-ai[google]`). In explicit `live`
    mode both are errors.
    """
    mode = provider_mode(service, provider)
    if mode == "mock":
        logger.info(f"service.{service}", provider=provider, mode="mock", reason="no key")
        return None
    try:
        built = build()
    except ImportError as e:
        if get_app_config().requested_mode(service) == "live":
            raise
        logger.warning(f"service.{service}", provider=provider, mode="mock", reason=f"missing package: {e}")
        return None
    logger.info(f"service.{service}", provider=provider, mode="live")
    return built


def build_services(config: AgentConfig, system_prompt: str) -> BuiltServices:
    """STT / LLM / TTS for one call of the agent `config`."""
    choices: Dict[str, ServiceChoice] = {}

    # ── LLM first: whether it is live decides if the mock STT may script the caller.
    llm_req = config.llm.provider
    llm_cfg = llm_settings(config.llm)
    llm = _live("llm", llm_req, lambda: build_llm(llm_req, llm_cfg, system_prompt))
    if llm is None:
        llm = _mock_llm()
        choices["llm"] = ServiceChoice("mock", llm_req, "mock", mode="mock")
    else:
        choices["llm"] = ServiceChoice(llm_req, llm_req, llm_cfg.get("model"))

    stt_req = config.stt.provider
    stt_cfg = stt_settings(config.stt, config.turn_taking)
    built_stt = _live("stt", stt_req, lambda: build_stt(stt_req, stt_cfg))
    if built_stt is None:
        stt, owns_turns = _mock_stt(scripted=choices["llm"].mode == "mock"), False
        choices["stt"] = ServiceChoice("mock", stt_req, "mock", mode="mock")
    else:
        stt, owns_turns = built_stt
        choices["stt"] = ServiceChoice(stt_req, stt_req, stt_cfg.get("model"))

    tts_req = config.tts.provider
    tts_cfg = tts_settings(config.tts)
    tts = _live("tts", tts_req, lambda: build_tts(tts_req, tts_cfg))
    if tts is None:
        tts = _mock_tts()
        choices["tts"] = ServiceChoice("mock", tts_req, "mock", mode="mock")
    else:
        choices["tts"] = ServiceChoice(tts_req, tts_req, tts_cfg.get("model"), voice=tts_cfg.get("voice"))

    return BuiltServices(
        stt=stt, llm=llm, tts=tts, stt_owns_turns=owns_turns, choices={k: choices[k] for k in ("stt", "llm", "tts")}
    )
