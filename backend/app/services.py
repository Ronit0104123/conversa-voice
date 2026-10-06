"""
Conversa Ai — Service Factory.

Reads models.yaml and instantiates the right Pipecat STT / LLM / TTS services.
This is the ONLY place where provider-specific Pipecat imports happen.

Mode resolution (see config.effective_mode): `auto` uses a live provider when
its API key is present and falls back to the mock otherwise, so the app always
starts. `live` with a missing key is a hard error.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict

import structlog
from pipecat.processors.frame_processor import FrameProcessor

from app.config import effective_mode, get_clinic_config, get_models_config, get_secrets, ollama_host
from app.mock.llm import MockLLMService
from app.mock.stt import MockSTTService
from app.mock.tts import MockTTSService

logger = structlog.get_logger(__name__)


@dataclass
class BuiltServices:
    stt: FrameProcessor
    llm: FrameProcessor
    tts: FrameProcessor
    # True when the STT does its own end-of-turn detection (Deepgram Flux).
    stt_owns_turns: bool
    stt_name: str
    llm_name: str
    tts_name: str
    stt_model: str | None
    llm_model: str | None
    tts_model: str | None

    @property
    def llm_is_mock(self) -> bool:
        return isinstance(self.llm, MockLLMService)


def _key(provider: str) -> str:
    key = get_secrets().key_for(provider)
    if not key:
        raise RuntimeError(f"Live mode requested for '{provider}' but its API key is not set in .env")
    return key


def _clinic_keyterms() -> list[str]:
    clinic = get_clinic_config()
    terms = [clinic.name]
    for p in clinic.providers:
        terms.append(p.name.replace("Dr. ", "Doctor "))
        terms.append(p.name.split()[-1])
    return terms


# ── STT ───────────────────────────────────────────────────────────────────────

def build_stt(provider: str, cfg: Dict[str, Any]) -> tuple[FrameProcessor, bool]:
    if provider == "deepgram_flux":
        from pipecat.services.deepgram.flux.stt import DeepgramFluxSTTService

        settings: Dict[str, Any] = dict(model=cfg.get("model", "flux-general-en"))
        for k in ("eot_threshold", "eot_timeout_ms", "eager_eot_threshold"):
            if cfg.get(k) is not None:
                settings[k] = cfg[k]
        settings["keyterm"] = list(dict.fromkeys([*cfg.get("keyterm", []), *_clinic_keyterms()]))
        return (
            DeepgramFluxSTTService(
                api_key=_key(provider),
                settings=DeepgramFluxSTTService.Settings(**settings),
                # Answer Flux's predicted end of turn early; unconfirmed replies are discarded.
                enable_eager_end_of_turn=cfg.get("eager_eot_threshold") is not None,
                mip_opt_out=True,
            ),
            True,
        )
    if provider == "deepgram":
        from pipecat.services.deepgram.stt import DeepgramSTTService

        return (
            DeepgramSTTService(
                api_key=_key(provider),
                settings=DeepgramSTTService.Settings(
                    model=cfg.get("model", "nova-3-medical"),
                    language=cfg.get("language", "en-US"),
                    keyterm=_clinic_keyterms(),
                    smart_format=True,
                ),
            ),
            False,
        )
    if provider == "sarvam":
        from pipecat.services.sarvam.stt import SarvamRealtimeSTTService

        clinic = get_clinic_config()
        vocab = ", ".join(
            [clinic.name, *(p.name for p in clinic.providers), *cfg.get("prompt_terms", [])]
        )
        # Manual endpointing: our VAD + Smart Turn decide when the caller has
        # finished, and Sarvam transcribes the whole utterance in one piece
        # (its own server-side VAD split sentences and dropped words at the cuts).
        return (
            SarvamRealtimeSTTService(
                api_key=_key(provider),
                endpointing="manual",
                prefix_padding_ms=int(cfg.get("prefix_padding_ms", 300)),
                settings=SarvamRealtimeSTTService.Settings(
                    model=cfg.get("model", "saaras:v3-realtime"),
                    language_code=cfg.get("language", "en-IN"),
                    stream_type=cfg.get("stream_type", "balanced"),
                    prompt=f"Phone call to a medical clinic. Words likely: {vocab}.",
                ),
            ),
            False,
        )
    raise ValueError(f"Unsupported STT provider: {provider}")


# ── LLM ───────────────────────────────────────────────────────────────────────

def build_llm(provider: str, cfg: Dict[str, Any], system_instruction: str) -> FrameProcessor:
    max_tokens = int(cfg.get("max_tokens", 400))
    if provider == "ollama":
        from pipecat.services.ollama.llm import OLLamaLLMService

        return OLLamaLLMService(
            base_url=f"{ollama_host()}/v1",
            settings=OLLamaLLMService.Settings(
                model=cfg.get("model", "gpt-oss:120b-cloud"),
                max_completion_tokens=max_tokens,
                system_instruction=system_instruction,
                extra={"reasoning_effort": cfg["reasoning_effort"]} if cfg.get("reasoning_effort") else {},
            ),
        )
    if provider == "groq":
        from pipecat.services.groq.llm import GroqLLMService

        settings_kw: Dict[str, Any] = dict(
            model=cfg.get("model", "openai/gpt-oss-120b"),
            max_completion_tokens=max_tokens,
            system_instruction=system_instruction,
        )
        if cfg.get("reasoning_effort"):
            settings_kw["reasoning_effort"] = cfg["reasoning_effort"]
        return GroqLLMService(api_key=_key(provider), settings=GroqLLMService.Settings(**settings_kw))
    if provider in ("anthropic", "anthropic_sonnet"):
        from pipecat.services.anthropic.llm import AnthropicLLMService

        settings: Dict[str, Any] = dict(
            model=cfg.get("model", "claude-haiku-4-5"),
            max_tokens=max_tokens,
            enable_prompt_caching=bool(cfg.get("enable_prompt_caching", True)),
            system_instruction=system_instruction,
        )
        if cfg.get("temperature") is not None:
            settings["temperature"] = float(cfg["temperature"])
        if cfg.get("thinking"):
            settings["thinking"] = AnthropicLLMService.ThinkingConfig(type=cfg["thinking"])
        return AnthropicLLMService(
            api_key=_key(provider),
            settings=AnthropicLLMService.Settings(**settings),
            retry_on_timeout=True,
        )
    if provider == "openai":
        from pipecat.services.openai.llm import OpenAILLMService

        return OpenAILLMService(
            api_key=_key(provider),
            settings=OpenAILLMService.Settings(
                model=cfg.get("model", "gpt-4.1"),
                max_completion_tokens=max_tokens,
                system_instruction=system_instruction,
            ),
        )
    if provider == "google":
        from pipecat.services.google.llm import GoogleLLMService

        return GoogleLLMService(
            api_key=_key(provider),
            settings=GoogleLLMService.Settings(
                model=cfg.get("model", "gemini-3.6-flash"),
                max_tokens=max_tokens,
                system_instruction=system_instruction,
            ),
        )
    raise ValueError(f"Unsupported LLM provider: {provider}")


# ── TTS ───────────────────────────────────────────────────────────────────────

def build_tts(provider: str, cfg: Dict[str, Any]) -> FrameProcessor:
    if provider == "deepgram_flux":
        from pipecat.services.deepgram.flux.tts import DeepgramFluxTTSService

        from pipecat.services.tts_service import TextAggregationMode

        return DeepgramFluxTTSService(
            api_key=_key(provider),
            mip_opt_out=True,
            # Whole sentences give smooth, natural prosody; raw token streaming
            # sounds choppy when the LLM streams in bursts.
            text_aggregation_mode=TextAggregationMode.SENTENCE
            if cfg.get("aggregation", "sentence") == "sentence"
            else TextAggregationMode.TOKEN,
            settings=DeepgramFluxTTSService.Settings(
                voice=cfg.get("voice", "flux-heather-en"), speed=float(cfg.get("speed", 1.0))
            ),
        )
    if provider == "cartesia":
        from pipecat.services.cartesia.tts import CartesiaTTSService, GenerationConfig

        return CartesiaTTSService(
            api_key=_key(provider),
            settings=CartesiaTTSService.Settings(
                voice=cfg.get("voice_id"),
                model=cfg.get("model", "sonic-3.6"),
                language=cfg.get("language", "en"),
                generation_config=GenerationConfig(speed=float(cfg.get("speed", 1.0))),
            ),
        )
    if provider == "elevenlabs":
        from pipecat.services.elevenlabs.tts import ElevenLabsTTSService

        return ElevenLabsTTSService(
            api_key=_key(provider),
            settings=ElevenLabsTTSService.Settings(
                voice=cfg.get("voice_id"), model=cfg.get("model", "eleven_flash_v2_5")
            ),
        )
    if provider == "inworld":
        from pipecat.services.inworld.tts import InworldTTSService

        return InworldTTSService(
            api_key=_key(provider),
            settings=InworldTTSService.Settings(
                voice=cfg.get("voice_id"), model=cfg.get("model", "inworld-tts-2")
            ),
        )
    if provider == "deepgram":
        from pipecat.services.deepgram.tts import DeepgramTTSService

        return DeepgramTTSService(
            api_key=_key(provider),
            settings=DeepgramTTSService.Settings(voice=cfg.get("voice", "aura-2-thalia-en")),
        )
    if provider == "sarvam":
        from pipecat.services.sarvam.tts import SarvamTTSService

        settings_kw: Dict[str, Any] = dict(model=cfg.get("model", "bulbul:v3"), language=cfg.get("language", "en-IN"))
        if cfg.get("voice"):
            settings_kw["voice"] = cfg["voice"]
        return SarvamTTSService(api_key=_key(provider), settings=SarvamTTSService.Settings(**settings_kw))
    raise ValueError(f"Unsupported TTS provider: {provider}")


# ── Assembly ──────────────────────────────────────────────────────────────────

def build_services(system_instruction: str) -> BuiltServices:
    mods = get_models_config()
    names: Dict[str, str] = {}
    models: Dict[str, str | None] = {}

    def resolve(service: str) -> tuple[str, Dict[str, Any]]:
        provider = mods.provider(service)
        mode = effective_mode(service)
        if mode == "mock":
            provider = "mock"
        cfg = mods.provider_config(service, provider)
        names[service] = provider
        models[service] = cfg.get("model") or cfg.get("voice_id") or cfg.get("voice")
        logger.info(f"service.{service}", provider=provider, model=models[service], mode=mode)
        return provider, cfg

    stt_p, stt_cfg = resolve("stt")
    llm_live = effective_mode("llm") == "live"
    if stt_p == "mock":
        stt, owns_turns = (
            MockSTTService(
                phrases=stt_cfg.get("canned_phrases"),
                fake_delay_ms=stt_cfg.get("fake_delay_ms", 250),
                interim_count=stt_cfg.get("interim_count", 3),
                scripted=not llm_live,
            ),
            False,
        )
    else:
        stt, owns_turns = build_stt(stt_p, stt_cfg)

    llm_p, llm_cfg = resolve("llm")
    llm = (
        MockLLMService(
            fake_ttfb_ms=llm_cfg.get("fake_ttfb_ms", 350),
            tokens_per_second=llm_cfg.get("tokens_per_second", 45),
        )
        if llm_p == "mock"
        else build_llm(llm_p, llm_cfg, system_instruction)
    )

    tts_p, tts_cfg = resolve("tts")
    tts = (
        MockTTSService(
            fake_ttfb_ms=tts_cfg.get("fake_ttfb_ms", 90),
            chunk_duration_ms=tts_cfg.get("chunk_duration_ms", 20),
            sample_rate=tts_cfg.get("sample_rate", 24000),
            channels=tts_cfg.get("channels", 1),
        )
        if tts_p == "mock"
        else build_tts(tts_p, tts_cfg)
    )

    return BuiltServices(
        stt=stt,
        llm=llm,
        tts=tts,
        stt_owns_turns=owns_turns,
        stt_name=names["stt"],
        llm_name=names["llm"],
        tts_name=names["tts"],
        stt_model=models["stt"],
        llm_model=models["llm"],
        tts_model=models["tts"],
    )
