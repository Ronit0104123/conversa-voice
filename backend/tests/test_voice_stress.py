"""Scripted voice callers and the health checks every voice test call gets."""
import asyncio
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import numpy as np
import pytest

from app.agents.schema import AgentConfig
from app.evals.checks import evaluate, relative_date
from app.evals.scenarios import TEMPLATE_SUITES, Expectation, Scenario, load_suite
from app.evals.simulator import Conversation, ToolCall
from app.evals.voice import scripted, transport
from app.evals.voice.health import Spoken, health_checks, heard_for, negated, plain
from app.evals.voice.speech import RATE
from app.llm import ChatResult

TUESDAY = date(2026, 12, 15)
T0 = datetime(2026, 12, 15, 10, 0, tzinfo=timezone.utc)


def at(secs: float) -> datetime:
    return T0 + timedelta(seconds=secs)


def user(text: str, secs: float) -> dict:
    return {"role": "user", "text": text, "at": at(secs).isoformat()}


def by_name(checks):
    return {c.name: c for c in checks}


@pytest.mark.parametrize("spec,expected", [
    ("@tomorrow", "2026-12-16"), ("@+2", "2026-12-17"), ("@saturday", "2026-12-19"),
    ("@tuesday", "2026-12-22"),  # the next one, never today
    ("@someday", None),
])
def test_relative_dates_count_from_the_agents_today(spec, expected):
    assert relative_date(spec, TUESDAY) == expected


def test_tool_arguments_can_be_relative_dates_or_contain_text():
    convo = Conversation(tool_calls=[
        ToolCall("update_order", {"action": "reschedule", "delivery_date": "2026-12-19", "address": "B-204, Wakad, Pune"}, {}, True)
    ])
    expect = Expectation(
        tools=[{"name": "update_order", "arguments": {"delivery_date": "@saturday", "address": "~wakad"}}],
        never_calls=[{"name": "update_order", "arguments": {"action": "confirm"}}],
        ends_call=False,
    )
    assert all(c.passed for c in evaluate(expect, convo, None, today=TUESDAY))
    assert not evaluate(expect, convo, None, today=date(2026, 12, 19))[0].passed  # on a Saturday it means next week's
    convo.tool_calls.append(ToolCall("update_order", {"action": "confirm"}, {}, True))
    banned = evaluate(expect, convo, None, today=TUESDAY)[1]
    assert not banned.passed and "confirm" in banned.detail


def test_negations_are_whole_words():
    assert negated("नहीं, कुछ और मदद नहीं चाहिए") and negated("cancel मत करो") and negated("No thanks")
    assert not negated("कुछ और मदद चाहिए?") and not negated("nothing") and not negated("नमस्ते")


def test_pause_marks_are_not_words():
    assert plain("नया address है | B-204 |  Wakad") == "नया address है B-204 Wakad"


def test_each_caller_line_gets_the_turns_heard_until_the_next():
    spoken = [Spoken("हां", at(0), at(1)), Spoken("नहीं", at(10), at(11))]
    transcript = [user("हां", 1.8), {"role": "assistant", "text": "x", "at": at(3).isoformat()}, user("नहीं", 11.6)]
    assert heard_for(spoken, transcript) == ["हां", "नहीं"]


def healthy(**over):
    args = dict(
        spoken=[Spoken("नहीं, कुछ और मदद नहीं चाहिए", at(0), at(2))],
        transcript=[user("नहीं, कुछ और मदद नहीं चाहिए", 2.5)],
        stages=[{"code": "connected"}],
        latencies_ms=[1800, 2900],
        greeting_secs=1.2,
    )
    return health_checks(**{**args, **over})


def test_a_clean_call_passes_every_health_check():
    checks = healthy()
    assert all(c.passed for c in checks), [c for c in checks if not c.passed]
    assert 'kept every "no"' in by_name(checks)


def test_a_dropped_no_fails_the_call():
    check = by_name(healthy(transcript=[user("कुछ और मदद चाहिए?", 2.5)]))['kept every "no"']
    assert not check.passed and "कुछ और मदद चाहिए?" in check.detail


def test_a_line_nobody_heard_fails_unless_it_was_said_over_the_greeting():
    assert not by_name(healthy(transcript=[]))["heard every caller line"].passed
    over_greeting = [Spoken("Hello?", at(0), at(1), expect_heard=False)]
    assert by_name(healthy(spoken=over_greeting, transcript=[]))["heard every caller line"].passed


@pytest.mark.parametrize("over,name", [
    ({"greeting_secs": float("inf")}, "greeting starts within 3 s"),
    ({"greeting_secs": 4.2}, "greeting starts within 3 s"),
    ({"stages": [{"code": "error", "detail": "TTS failed"}]}, "no pipeline errors"),
    ({"spoken": [Spoken("नहीं, कुछ और मदद नहीं चाहिए", at(0), at(2), agent_started_at=0.9)]}, "agent never talked over the caller"),
    ({"spoken": [Spoken("नहीं, कुछ और मदद नहीं चाहिए", at(0), at(2), cuts_in=True, agent_stopped_at=1.6)]},
     "agent stopped within 1 s when cut off"),
    ({"spoken": [Spoken("नहीं, कुछ और मदद नहीं चाहिए", at(0), at(2), cuts_in=True)]}, "agent stopped within 1 s when cut off"),
    ({"latencies_ms": [1800, 3900]}, "every reply within 3.5 s"),
])
def test_one_bad_moment_fails_its_health_check(over, name):
    checks = by_name(healthy(**over))
    assert not checks[name].passed
    assert sum(not c.passed for c in checks.values()) == 1


def test_no_greeting_check_when_the_caller_speaks_first():
    assert "greeting starts within 3 s" not in by_name(healthy(greeting_secs=None))


def test_the_stress_suite_loads():
    suite = load_suite(TEMPLATE_SUITES / "stress" / "cod.yaml")
    ids = [s.id for s in suite.scenarios]
    assert len(ids) == len(set(ids)) >= 8
    assert any(s.interrupt for s in suite.scenarios) and any(s.opens_with for s in suite.scenarios)


async def test_a_paused_line_is_its_parts_with_exact_silences_between():
    async def speak(text, voice):
        pad = np.zeros(800, dtype="<i2")  # TTS padding, trimmed away between parts
        return np.concatenate([pad, np.full(len(text) * 10, 1000, dtype="<i2"), pad]).tobytes()

    agent = SimpleNamespace(id="a", version=1, config=AgentConfig())
    call = scripted.ScriptedCall(agent, Scenario(id="s", caller="x"), chat_fn=None, speak=speak, caller_model=None)
    pcm = np.frombuffer(await call._speech("ab | cde"), dtype="<i2")
    gap = int(RATE * scripted.PAUSE_SECS)
    assert len(pcm) == 20 + gap + 30
    assert not pcm[20 : 20 + gap].any()
    assert len(await call._speech("ab")) == (800 * 2 + 20) * 2  # one part: as synthesized


async def test_the_script_runs_before_the_persona_takes_over(monkeypatch):
    agent = SimpleNamespace(id="a", version=1, config=AgentConfig(first_message_mode="assistant_first"))
    said, personas = [], []

    async def silence(text, voice):
        return b""

    async def persona(messages, **kwargs):
        personas.append(messages[0]["content"])
        return ChatResult(message={"content": "ठीक है [HANGUP]"}, latency_ms=1)

    call = scripted.ScriptedCall(
        agent, Scenario(id="s", caller="You are Rahul.", lines=["हां", ""], opens_with="Hello?"),
        chat_fn=persona, speak=silence, caller_model=None,
    )
    call.transport.input().ready.set()

    async def say(text, bot, **kwargs):
        said.append((text, kwargs.get("expect_heard", True)))

    async def reply(bot):
        said.append("agent")
        return True

    monkeypatch.setattr(call, "_say", say)
    monkeypatch.setattr(call, "_agent_turn", reply)
    monkeypatch.setattr(scripted, "PICK_UP_SECS", 0)
    assert await call._talk(asyncio.current_task(), 8) == "caller_hangup"
    assert said == [("Hello?", False), "agent", ("हां", True), "agent", "agent", ("ठीक है", True), "agent"]
    assert "Today is" in personas[0]


async def test_saying_a_line_notes_when_the_agent_talks_over_it(monkeypatch):
    agent = SimpleNamespace(id="a", version=1, config=AgentConfig())

    async def speak(text, voice):
        return bytes(int(RATE * 0.6) * 2)  # 0.6 s of the caller

    call = scripted.ScriptedCall(agent, Scenario(id="s", caller="x"), chat_fn=None, speak=speak, caller_model=None)
    source, output = call.transport.input(), call.transport.output()

    # Advance the media clock on each poll. A loaded event loop can delay
    # both a real-time playback task and the observer by hundreds of ms.
    elapsed = 0.0
    clock = SimpleNamespace(monotonic=lambda: 100 + elapsed)

    async def advance(seconds):
        nonlocal elapsed
        elapsed = round(elapsed + seconds, 6)
        if elapsed >= 0.3:
            output.last_audio_at = clock.monotonic()
        if elapsed >= 0.6:
            source._pending.clear()

    monkeypatch.setattr(scripted, "time", clock)
    monkeypatch.setattr(transport, "time", clock)
    monkeypatch.setattr(scripted, "asyncio", SimpleNamespace(sleep=advance))
    await call._say("हां", asyncio.current_task())
    line = call.spoken[-1]
    assert line.text == "हां" and 0.3 <= line.agent_started_at <= 0.3 + scripted.POLL_SECS


def test_negation_survives_apostrophes():
    assert negated("Don't confirm this")
    assert negated("I didn’t order this")
    assert not negated("It's mine")


async def test_caller_cut_off_mid_word_is_not_omitted():
    agent = SimpleNamespace(id="a", version=1, config=AgentConfig())

    async def speak(text, voice):
        return bytes(RATE * 2)

    call = scripted.ScriptedCall(agent, Scenario(id="s", caller="x"), chat_fn=None, speak=speak, caller_model=None)
    bot = asyncio.create_task(asyncio.sleep(0.01))
    await call._say("wait", bot)
    assert call.spoken[0].truncated
    checks = health_checks(call.spoken, [], [], [], None)
    assert any(not c.passed and "before hangup" in c.name for c in checks)


async def test_single_line_preserves_quiet_speech_and_only_removes_excess_digital_silence():
    original = np.array([0, 2, 1, 0, -1] + [0] * RATE, dtype="<i2")

    async def speak(text, voice):
        return original.tobytes()

    agent = SimpleNamespace(id="a", version=1, config=AgentConfig())
    call = scripted.ScriptedCall(agent, Scenario(id="s", caller="x"), chat_fn=None, speak=speak, caller_model=None)
    assert await call._speech("Hi") == original[:5 + RATE // 10].tobytes()


async def test_noisy_synthetic_tail_keeps_internal_pauses_and_soft_final_syllables():
    # Keep the quiet syllable after a long near-silent pause, even when
    # the preceding sound is at the negative limit of signed 16-bit PCM.
    speech = [-32768] + [3, -4] * RATE + [17, -18]
    original = np.array(speech + [3, -4] * RATE + [-10, 10], dtype="<i2")

    async def speak(text, voice):
        return original.tobytes()

    agent = SimpleNamespace(id="a", version=1, config=AgentConfig())
    call = scripted.ScriptedCall(agent, Scenario(id="s", caller="x"), chat_fn=None, speak=speak, caller_model=None)
    assert await call._speech("Hi") == original[:len(speech) + RATE // 10].tobytes()
