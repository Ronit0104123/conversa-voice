"""Services build from an agent's config (no network needed)."""
import pytest

import app.config as config
from app.agents.schema import AgentConfig
from app.mock.llm import MockLLMService
from app.services import build_services, llm_settings, stt_settings, tts_settings


@pytest.fixture
def no_ollama(monkeypatch):
    monkeypatch.setattr(config, "ollama_available", lambda: False)


def agent(**kw) -> AgentConfig:
    return AgentConfig.model_validate(kw)


def test_mock_fallback_without_keys(no_ollama):
    svc = build_services(AgentConfig(), "prompt")
    assert svc.llm_is_mock and svc.stt_name == "mock" and svc.tts_name == "mock"
    stack = svc.record_stack()
    assert stack["mode"] == "mock" and stack["llm"] == "mock"
    assert stack["llm_requested"] == "ollama" and stack["tts_requested"] == "sarvam"
    session = svc.session_stack()
    assert session["live"] is False and session["stt"]["configured_provider"] == "deepgram_flux"


def test_live_mode_without_key_is_an_error(monkeypatch, no_ollama):
    monkeypatch.setenv("PROVIDER_MODE", "live")
    with pytest.raises(RuntimeError):
        build_services(agent(stt={"provider": "deepgram"}), "prompt")


def test_default_free_stack(monkeypatch):
    monkeypatch.setenv("DEEPGRAM_API_KEY", "test-key")
    monkeypatch.setenv("SARVAM_API_KEY", "test-key")
    monkeypatch.setattr(config, "ollama_available", lambda: True)
    svc = build_services(AgentConfig(), "prompt")
    assert type(svc.stt).__name__ == "DeepgramFluxSTTService" and svc.stt_owns_turns
    assert type(svc.llm).__name__ == "OLLamaLLMService"
    assert type(svc.tts).__name__ == "SarvamTTSService"
    assert svc.llm_model == "gpt-oss:120b-cloud"
    stack = svc.record_stack()
    assert stack["mode"] == "live" and stack["tts_voice"] == "priya" and "llm_requested" not in stack


def test_flux_gets_turn_settings_and_keyterms(monkeypatch):
    monkeypatch.setenv("DEEPGRAM_API_KEY", "test-key")
    cfg = agent(
        stt={"provider": "deepgram_flux", "keyterms": ["Conversa", " ", "Pipecat"]},
        turn_taking={"eot_threshold": 0.8, "eot_timeout_ms": 3000, "interruptions_enabled": False},
    )
    svc = build_services(cfg, "prompt")
    s = svc.stt._settings
    assert (s.eot_threshold, s.eot_timeout_ms) == (0.8, 3000)
    assert s.keyterm == ["Conversa", "Pipecat"]
    assert s.eager_eot_threshold is None and not svc.stt.eager_end_of_turn_enabled
    assert svc.stt._should_interrupt is False


def test_agent_overrides_merge_over_yaml_defaults():
    stt = stt_settings(agent(stt={"provider": "sarvam", "language": "hi-IN"}).stt, AgentConfig().turn_taking)
    assert stt["language"] == "hi-IN" and stt["model"] == "saaras:v3-realtime"  # override + yaml default
    llm = llm_settings(agent(llm={"provider": "openai", "temperature": 0.3, "max_tokens": 120}).llm)
    assert llm["model"] == "gpt-4.1" and llm["temperature"] == 0.3 and llm["max_tokens"] == 120
    assert "reasoning_effort" not in llm  # gpt-4.1 isn't a reasoning model
    llm = llm_settings(agent(llm={"provider": "groq", "reasoning_effort": "medium"}).llm)
    assert llm["reasoning_effort"] == "medium"
    tts = tts_settings(agent(tts={"provider": "cartesia", "speed": 1.2}).tts)
    assert tts["voice"] == "f786b574-daa5-4673-aa0c-cbe3e8534c02" and tts["speed"] == 1.2
    tts = tts_settings(agent(tts={"provider": "sarvam", "voice": "kabir"}).tts)
    assert tts["voice"] == "kabir" and tts["model"] == "bulbul:v3"


@pytest.mark.parametrize(
    "llm,tts,env,llm_cls,tts_cls",
    [
        ("groq", "deepgram", "GROQ_API_KEY", "GroqLLMService", "DeepgramTTSService"),
        ("anthropic", "cartesia", "ANTHROPIC_API_KEY", "AnthropicLLMService", "CartesiaTTSService"),
        ("openai", "elevenlabs", "OPENAI_API_KEY", "OpenAILLMService", "ElevenLabsTTSService"),
        ("groq", "deepgram_flux", "GROQ_API_KEY", "GroqLLMService", "DeepgramFluxTTSService"),
        ("groq", "inworld", "INWORLD_API_KEY", "GroqLLMService", "InworldTTSService"),
    ],
)
def test_alternate_providers(monkeypatch, llm, tts, env, llm_cls, tts_cls):
    for k in (env, "DEEPGRAM_API_KEY", "CARTESIA_API_KEY", "GROQ_API_KEY", "ELEVENLABS_API_KEY"):
        monkeypatch.setenv(k, "test-key")
    cfg = agent(llm={"provider": llm, "temperature": 0.5}, tts={"provider": tts, "speed": 1.1})
    svc = build_services(cfg, "prompt")
    assert type(svc.llm).__name__ == llm_cls
    assert type(svc.tts).__name__ == tts_cls
    assert svc.llm._settings.temperature == 0.5


def test_sarvam_stack(monkeypatch):
    monkeypatch.setenv("SARVAM_API_KEY", "test-key")
    cfg = agent(stt={"provider": "sarvam", "keyterms": ["Conversa"]}, tts={"provider": "sarvam", "speed": 1.3})
    svc = build_services(cfg, "prompt")
    assert type(svc.stt).__name__ == "SarvamRealtimeSTTService" and not svc.stt_owns_turns
    assert "Conversa" in svc.stt._settings.prompt
    assert type(svc.tts).__name__ == "SarvamTTSService" and svc.tts._settings.pace == 1.3


def test_missing_provider_package(monkeypatch):
    """A provider whose Pipecat extra isn't installed: mock in auto mode, error in live mode."""
    import app.services as services

    def missing(*_a, **_k):
        raise ImportError("No module named 'google.genai'")

    monkeypatch.setenv("GOOGLE_API_KEY", "test-key")
    monkeypatch.setattr(services, "build_llm", missing)
    svc = build_services(agent(llm={"provider": "google"}), "prompt")
    assert svc.llm_is_mock and svc.record_stack()["llm_requested"] == "google"
    monkeypatch.setenv("LLM_MODE", "live")
    with pytest.raises(ImportError):
        build_services(agent(llm={"provider": "google"}), "prompt")


def test_google_llm(monkeypatch):
    pytest.importorskip("google.genai")
    monkeypatch.setenv("GOOGLE_API_KEY", "test-key")
    svc = build_services(agent(llm={"provider": "google", "temperature": 0.2}), "prompt")
    assert type(svc.llm).__name__ == "GoogleLLMService"


def test_unknown_provider_falls_back_to_mock(no_ollama):
    svc = build_services(agent(tts={"provider": "not-a-provider"}), "prompt")
    assert svc.tts_name == "mock"


def test_mock_llm_is_generic():
    llm = MockLLMService()
    assert "mock" in llm._reply(None).lower()
    assert "mock" in llm._reply("What can you do?").lower()
    assert "goodbye" in llm._reply("No, that's everything. Thanks!").lower()
