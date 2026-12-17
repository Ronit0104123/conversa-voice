"""
Conversa — service factory.

Builds the Pipecat STT / LLM / TTS services for one call from the agent's
config. This is the ONLY place where provider-specific Pipecat imports happen.

Every agent runs on the fixed stack in config/models.yaml (Deepgram Nova-3,
OpenAI gpt-4.1-mini, Azure Neural TTS); the agent sets keyterms, voice, speed
and temperature.

Mode resolution (config.provider_mode): `auto` uses a live provider when its
API key is present and falls back to the mock otherwise, so a call always
starts; `live` with a missing key is a hard error. What actually ran is
recorded on the call (BuiltServices.record_stack).
"""
from __future__ import annotations

import asyncio
import os
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Optional, TypeVar

import structlog
from pipecat.processors.frame_processor import FrameProcessor

from app.agents.schema import AgentConfig, LLMConfig, STTConfig, TTSConfig
from app.config import get_app_config, get_models_config, get_secrets, provider_mode
from app.mock.llm import MockLLMService
from app.mock.stt import MockSTTService
from app.mock.tts import MockTTSService

logger = structlog.get_logger(__name__)
T = TypeVar("T")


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

    async def warm_llm(self) -> None:
        """Open the call's HTTP connection while the greeting plays.

        A model metadata lookup carries no conversation and generates no
        tokens. Restricted keys may disallow it, so never depend on it.
        """
        if self.llm_is_mock or self.llm_name != "openai" or not self.llm_model:
            return
        try:
            async with asyncio.timeout(2.0):
                await self.llm._client.models.retrieve(self.llm_model)
        except Exception as exc:
            logger.debug("llm.warmup_skipped", reason=type(exc).__name__)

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


# ── STT: Deepgram Nova-3 ──────────────────────────────────────────────────────

def stt_settings(cfg: STTConfig) -> Dict[str, Any]:
    """models.yaml defaults + the agent's keyterms."""
    merged = _defaults("stt", cfg.provider)
    merged["keyterms"] = [t.strip() for t in cfg.keyterms if t and t.strip()]
    return merged


def build_stt(provider: str, cfg: Dict[str, Any]) -> FrameProcessor:
    from pipecat.services.deepgram.stt import DeepgramSTTService

    from app.agent.deepgram_stt import FinalizingDeepgramSTTService

    # Our VAD + Smart Turn end the caller's turn; Pipecat sends Deepgram a
    # Finalize at each VAD stop, so the final transcript arrives right away.
    settings: Dict[str, Any] = dict(
        model=cfg.get("model") or "nova-3",
        language=cfg.get("language") or "hi",
        numerals=True,
        interim_results=True,
        punctuate=bool(cfg.get("punctuate", True)),
    )
    if cfg.get("keyterms"):
        settings["keyterm"] = list(cfg["keyterms"])
    base_url = os.getenv("DEEPGRAM_BASE_URL", cfg.get("base_url") or "")
    return FinalizingDeepgramSTTService(
        api_key=_key(provider),
        base_url=base_url.strip(),
        settings=DeepgramSTTService.Settings(**settings),
        ttfs_p99_latency=float(cfg.get("final_transcript_timeout_secs") or 0.9),
    )


# ── LLM: OpenAI ───────────────────────────────────────────────────────────────

def llm_settings(cfg: LLMConfig) -> Dict[str, Any]:
    merged = _defaults("llm", cfg.provider)
    merged["model"] = cfg.model
    merged["max_tokens"] = cfg.max_tokens
    if cfg.temperature is not None:
        merged["temperature"] = cfg.temperature
    return merged


def build_llm(provider: str, cfg: Dict[str, Any], system_instruction: str) -> FrameProcessor:
    from app.agent.tool_start import ToolAnnouncingLLMService

    settings: Dict[str, Any] = dict(
        model=cfg.get("model") or "gpt-4.1-mini",
        max_completion_tokens=int(cfg.get("max_tokens", 400)),
        system_instruction=system_instruction,
    )
    if cfg.get("temperature") is not None:
        settings["temperature"] = float(cfg["temperature"])
    # A slow tool selection can take 2.5–3 seconds to open. Restarting
    # at 2.5 seconds can double that wait. Retry once on a longer stall
    # and never after speech or tool arguments have started arriving.
    return ToolAnnouncingLLMService(
        api_key=_key(provider), settings=ToolAnnouncingLLMService.Settings(**settings),
        retry_on_timeout=True, retry_timeout_secs=3.25,
    )


# ── TTS: Azure Neural ─────────────────────────────────────────────────────────

def tts_settings(cfg: TTSConfig) -> Dict[str, Any]:
    merged = _defaults("tts", cfg.provider)
    if cfg.voice:
        merged["voice"] = cfg.voice
    merged["speed"] = cfg.speed
    return merged


def azure_region(cfg: Dict[str, Any]) -> str:
    return os.getenv("AZURE_SPEECH_REGION") or cfg.get("region") or "centralindia"


def build_tts(provider: str, cfg: Dict[str, Any]) -> FrameProcessor:
    from pipecat.services.azure.tts import AzureTTSService

    from app.agent.azure_tts import WarmAzureTTSService
    from app.agent.first_clause import speak_first_clause_early

    settings: Dict[str, Any] = dict(
        voice=cfg.get("voice") or "hi-IN-SwaraNeural",
        language=cfg.get("language") or "hi-IN",
        effect=None,  # Pipecat logs an error for every settings field left unset
    )
    speed = float(cfg.get("speed") or 1.0)
    if abs(speed - 1.0) > 1e-6:  # SSML prosody rate as a multiplier; only when changed
        settings["rate"] = f"{_clamp(speed, 0.5, 2.0):.2f}"
    tts = WarmAzureTTSService(api_key=_key(provider), region=azure_region(cfg), settings=AzureTTSService.Settings(**settings))
    return speak_first_clause_early(tts)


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
        reason = "no key" if get_app_config().requested_mode(service) == "auto" else "mock mode"
        logger.info(f"service.{service}", provider=provider, mode="mock", reason=reason)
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
    stt_cfg = stt_settings(config.stt)
    stt = _live("stt", stt_req, lambda: build_stt(stt_req, stt_cfg))
    if stt is None:
        stt = _mock_stt(scripted=choices["llm"].mode == "mock")
        choices["stt"] = ServiceChoice("mock", stt_req, "mock", mode="mock")
    else:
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
        stt=stt, llm=llm, tts=tts, choices={k: choices[k] for k in ("stt", "llm", "tts")}
    )
