"""Services build from an agent's config (no network needed)."""
import pytest

from app.agents.schema import AgentConfig
from app.mock.llm import MockLLMService
from app.services import build_services, llm_settings, stt_settings, tts_settings


def agent(**kw) -> AgentConfig:
    return AgentConfig.model_validate(kw)


@pytest.fixture
def keys(monkeypatch):
    monkeypatch.setenv("SARVAM_API_KEY", "test-key")
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")


def test_mock_fallback_without_keys():
    svc = build_services(AgentConfig(), "prompt")
    assert svc.llm_is_mock and svc.stt_name == "mock" and svc.tts_name == "mock"
    stack = svc.record_stack()
    assert stack["mode"] == "mock" and stack["llm"] == "mock"
    assert stack["llm_requested"] == "openai" and stack["tts_requested"] == "sarvam"
    session = svc.session_stack()
    assert session["live"] is False and session["stt"]["configured_provider"] == "sarvam"


def test_live_mode_without_key_is_an_error(monkeypatch):
    monkeypatch.setenv("PROVIDER_MODE", "live")
    with pytest.raises(RuntimeError):
        build_services(AgentConfig(), "prompt")


def test_the_stack(keys):
    svc = build_services(AgentConfig(), "prompt")
    assert type(svc.stt).__name__ == "PrerollSarvamSTTService"
    assert svc.stt._settings.model == "saaras:v4" and svc.stt._settings.mode == "codemix"
    assert type(svc.llm).__name__ == "OpenAILLMService" and svc.llm_model == "gpt-4.1-mini"
    assert type(svc.tts).__name__ == "SarvamTTSService" and svc.tts._settings.language == "hi-IN"
    stack = svc.record_stack()
    assert stack["mode"] == "live" and stack["tts_voice"] == "ritu" and "llm_requested" not in stack


def test_agent_settings(keys):
    stt = stt_settings(agent(stt={"keyterms": ["Zivo", " "]}).stt)
    assert stt["keyterms"] == ["Zivo"] and stt["preroll_ms"] == 500
    llm = llm_settings(agent(llm={"temperature": 0.3, "max_tokens": 120}).llm)
    assert llm["model"] == "gpt-4.1-mini" and llm["temperature"] == 0.3 and llm["max_tokens"] == 120
    tts = tts_settings(agent(tts={"voice": "shubh", "speed": 1.2}).tts)
    assert tts["voice"] == "shubh" and tts["speed"] == 1.2
    svc = build_services(agent(stt={"keyterms": ["Zivo"]}, llm={"temperature": 0.5}, tts={"voice": "shubh", "speed": 1.2}), "p")
    assert "Zivo" in svc.stt._settings.prompt
    assert svc.llm._settings.temperature == 0.5
    assert svc.tts._settings.voice == "shubh" and svc.tts._settings.pace == 1.2


def test_older_configs_are_moved_onto_the_stack():
    cfg = agent(
        stt={"provider": "deepgram_flux", "model": "flux-general-en"},
        llm={"provider": "groq", "model": "openai/gpt-oss-120b", "reasoning_effort": "low"},
        tts={"provider": "deepgram", "voice": "aura-2-thalia-en", "speed": 1.3},
        turn_taking={"end_of_turn": "stt", "eot_threshold": 0.8},
    )
    assert (cfg.stt.provider, cfg.llm.provider, cfg.llm.model) == ("sarvam", "openai", "gpt-4.1-mini")
    assert (cfg.tts.provider, cfg.tts.voice, cfg.tts.speed) == ("sarvam", None, 1.0)
    assert cfg.turn_taking.end_of_turn == "auto"
    # A Sarvam voice saved by an older build is kept.
    assert agent(tts={"provider": "sarvam", "voice": "priya", "speed": 1.1}).tts.voice == "priya"


def test_missing_provider_package(monkeypatch, keys):
    """A Pipecat extra that isn't installed: mock in auto mode, error in live mode."""
    import app.services as services

    def missing(*_a, **_k):
        raise ImportError("No module named 'openai'")

    monkeypatch.setattr(services, "build_llm", missing)
    svc = build_services(AgentConfig(), "prompt")
    assert svc.llm_is_mock and svc.record_stack()["llm_requested"] == "openai"
    monkeypatch.setenv("LLM_MODE", "live")
    with pytest.raises(ImportError):
        build_services(AgentConfig(), "prompt")


def test_mock_llm_is_generic():
    llm = MockLLMService()
    assert "mock" in llm._reply(None).lower()
    assert "mock" in llm._reply("What can you do?").lower()
    assert "goodbye" in llm._reply("No, that's everything. Thanks!").lower()
