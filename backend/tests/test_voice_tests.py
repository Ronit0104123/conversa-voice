import asyncio
import time
import uuid

import pytest
from httpx import ASGITransport, AsyncClient
from pipecat.frames.frames import EndFrame, Frame, InputAudioRawFrame, OutputAudioRawFrame
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.transports.base_transport import TransportParams
from pipecat.workers.runner import WorkerRunner

from app.api import evals as evals_api
from app.api.main import app
from app.core.store import init_db
from app.evals.runner import RunResult, SuiteReport
from app.evals.voice import speech
from app.evals.voice.call import conversation
from app.evals.voice.transport import SimOutput, SimTransport

RATE = 16000


def test_a_saved_call_becomes_what_the_checks_read():
    saved = [
        {"role": "assistant", "text": "Namaste", "at": "t"},
        {"role": "user", "text": "haan", "at": "t"},
        {"role": "tool", "text": "update_order", "data": {"tool": "update_order", "ok": True, "arguments": {"action": "confirm"}}},
        {"role": "tool", "text": "Call ended", "data": {"type": "action", "kind": "end"}},
    ]
    convo = conversation(saved, "end_call", None)
    assert convo.agent_lines() == ["Namaste"] and convo.agent_turns == 1
    assert [(c.name, c.arguments, c.ok) for c in convo.tool_calls] == [("update_order", {"action": "confirm"}, True), ("end_call", {}, True)]
    assert convo.ended_by == "end_call" and convo.transcript[-1]["role"] == "tool"


def test_caller_voices_are_stable_and_never_the_agents(monkeypatch):
    monkeypatch.setattr(speech, "provider", lambda: "azure")
    assert speech.pick_voice("confirms") == speech.pick_voice("confirms")
    agent_voice = speech.pick_voice("confirms")
    assert speech.pick_voice("confirms", avoid=agent_voice) != agent_voice
    monkeypatch.setattr(speech, "provider", lambda: "openai")
    assert speech.pick_voice("confirms") in speech.OPENAI_VOICES


async def test_the_agents_audio_takes_as_long_as_it_lasts():
    out = SimOutput(TransportParams(audio_out_enabled=True))
    started = time.monotonic()
    assert await out.write_audio_frame(OutputAudioRawFrame(audio=bytes(int(RATE * 0.1) * 2), sample_rate=RATE, num_channels=1))
    assert time.monotonic() - started >= 0.09 and out.quiet_for() < 0.05


class Collect(FrameProcessor):
    def __init__(self) -> None:
        super().__init__()
        self.audio: list = []

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        await super().process_frame(frame, direction)
        if isinstance(frame, InputAudioRawFrame):
            self.audio.append((time.monotonic(), frame.audio))
        await self.push_frame(frame, direction)


async def test_the_caller_streams_speech_then_silence_in_real_time():
    transport = SimTransport(TransportParams(audio_in_enabled=True, audio_out_enabled=True))
    sink = Collect()
    worker = PipelineWorker(Pipeline([transport.input(), sink, transport.output()]), params=PipelineParams(audio_in_sample_rate=RATE))
    runner = WorkerRunner(handle_sigint=False)
    await runner.add_workers(worker)
    running = asyncio.create_task(runner.run())
    await asyncio.wait_for(transport.input().ready.wait(), 5)

    speech_ = b"\x01\x02" * int(RATE * 0.1)  # 100 ms of "speech"
    transport.input().say(speech_)
    assert transport.input().speaking
    await asyncio.sleep(0.3)
    assert not transport.input().speaking
    await worker.queue_frames([EndFrame()])
    await asyncio.wait_for(running, 5)

    frames = [a for _, a in sink.audio]
    assert all(len(a) == int(RATE * 0.02) * 2 for a in frames)  # 20 ms each, no gaps in the line
    joined = b"".join(frames)
    assert speech_ in joined and joined.endswith(bytes(int(RATE * 0.02) * 2))  # speech, then silence
    span = sink.audio[-1][0] - sink.audio[0][0]
    assert span >= (len(frames) - 2) * 0.02 * 0.8  # paced like a phone line, not all at once


# ── voice runs through the API ────────────────────────────────────────────────

@pytest.fixture
async def client(monkeypatch):
    monkeypatch.delenv("ADMIN_TOKEN", raising=False)
    monkeypatch.setattr(evals_api, "llm_ready", lambda: True)
    await init_db()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        yield ac


async def _agent_with_suite(client) -> str:
    agent_id = (await client.post("/api/agents", json={"name": f"Voice {uuid.uuid4().hex[:6]}"})).json()["id"]
    suite = f"suite: v\nagent_id: {agent_id}\nruns: 1\nscenarios:\n  - id: hello\n    caller: You say hello.\n"
    await client.put(f"/api/agents/{agent_id}/evals/suite", json={"yaml": suite})
    return agent_id


@pytest.mark.db
async def test_voice_runs_need_live_speech(client, monkeypatch):
    agent_id = await _agent_with_suite(client)
    monkeypatch.setattr(evals_api, "voice_blocker", lambda: "Voice tests need the live speech-to-text.")
    r = await client.post(f"/api/agents/{agent_id}/evals/runs", json={"mode": "voice"})
    assert r.status_code == 409 and "live speech-to-text" in r.json()["detail"]
    assert (await client.get(f"/api/agents/{agent_id}/evals")).json()["voice"]["blocker"]


@pytest.mark.db
async def test_voice_runs_keep_each_calls_id(client, monkeypatch):
    agent_id = await _agent_with_suite(client)
    monkeypatch.setattr(evals_api, "voice_blocker", lambda: None)
    seen = {}

    async def fake_voice_suite(agent, suite, *, runs, only, chat_fn, on_result):
        seen.update(agent=agent, runs=runs)
        result = RunResult(
            scenario="hello", run=1, passed=True, checks=[], ended_by="caller_hangup", agent_turns=2, tool_calls=[],
            analysis=None, transcript=[], agent_latencies_ms=[900.0], seconds=40.0, call_id="test-abc",
        )
        await on_result(result)
        return SuiteReport(suite=suite.suite, agent=agent.id, model="openai:gpt-4.1-mini", runs=[result])

    monkeypatch.setattr(evals_api, "run_voice_suite", fake_voice_suite)
    r = await client.post(f"/api/agents/{agent_id}/evals/runs", json={"mode": "voice"})
    assert r.status_code == 202 and r.json()["mode"] == "voice"
    await asyncio.gather(*list(evals_api._tasks))
    run = (await client.get(f"/api/evals/runs/{r.json()['id']}")).json()
    assert run["status"] == "done" and run["report"]["runs"][0]["call_id"] == "test-abc"
    assert seen["agent"].id == agent_id and seen["runs"] == 1


@pytest.mark.db
async def test_test_calls_stay_out_of_quality_review_and_datasets():
    from app.core.store import TEST_CHANNEL, CallRepo

    await init_db()
    agent_id = f"voice-{uuid.uuid4().hex[:6]}"
    shared = {"agent_id": agent_id, "quality": {"turns": 1}, "labels": [{"turn": 0}], "recording": {"file": "x.flac"}, "turn_log": {"turns": []}}
    await CallRepo.create(f"real-{agent_id}", channel="web", **shared)
    await CallRepo.create(f"test-{agent_id}", channel=TEST_CHANNEL, **shared)
    for rows in (
        await CallRepo.quality_rows(agent_id),
        await CallRepo.labelled_rows(agent_id),
        await CallRepo.recorded_rows(agent_id=agent_id),
    ):
        assert [r["_id"] if "_id" in r else r.get("id") for r in rows] == [f"real-{agent_id}"]
    assert {c.id for c in await CallRepo.recent(agent_id=agent_id)} == {f"real-{agent_id}", f"test-{agent_id}"}


@pytest.mark.parametrize("line,agent_ends,expected", [
    ("confirm", False, "max_turns"), ("confirm [HANGUP]", False, "caller_hangup"),
    ("confirm [HANGUP]", True, "end_call"), ("confirm", True, "end_call"),
])
async def test_last_spoken_turn_waits_for_the_agent(monkeypatch, line, agent_ends, expected):
    from types import SimpleNamespace

    from app.agents.schema import AgentConfig
    from app.evals.scenarios import Scenario
    from app.evals.voice import call
    from app.llm import ChatResult

    agent = SimpleNamespace(id="a", version=1, config=AgentConfig(first_message_mode="user_first"))
    events = []

    async def scripted(*args, **kwargs):
        return ChatResult(message={"content": line}, latency_ms=1)

    async def say(text, bot):
        events.append(text)

    async def reply(bot):
        events.append("answered")
        if agent_ends:
            voice.state.record.mark_stage("ended_by_agent")
        return not agent_ends

    voice = call.VoiceCall(agent, Scenario(id="one", caller="yes"), chat_fn=scripted, speak=None, caller_model=None)
    voice.transport.input().ready.set()
    monkeypatch.setattr(voice, "_say", say)
    monkeypatch.setattr(voice, "_agent_turn", reply)
    assert await voice._talk(asyncio.current_task(), 1) == expected
    assert events == ["confirm", "answered"]


def test_interrupted_fragments_dont_trigger_another_caller_turn():
    from types import SimpleNamespace

    from app.agents.schema import AgentConfig
    from app.evals.scenarios import Scenario
    from app.evals.voice.call import VoiceCall

    agent = SimpleNamespace(id="demo", version=1, config=AgentConfig())
    call = VoiceCall(agent, Scenario(id="split", caller="x"), chat_fn=None, speak=None, caller_model=None)
    output = call.transport.output()
    call.caller_done_at = time.monotonic() - 3
    output.last_audio_at = call.caller_done_at - 1
    call.state.record.add_line("assistant", "Sorry")
    assert not call._agent_done()
    output.last_audio_at = call.caller_done_at + 1
    call.state.record.add_line("assistant", "Sorry, I was", interrupted=True)
    assert not call._agent_done()
    call.state.record.add_line("assistant", "One moment", data={"filler": True})
    assert not call._agent_done()
    call.state.record.add_line("assistant", "Can I speak with Daniel?")
    assert call._agent_done()


async def test_studio_voice_runs_honor_scripts_in_mixed_suites(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from app.agents.schema import AgentConfig
    from app.evals.scenarios import Suite
    from app.evals.voice import scripted, suite

    agent = SimpleNamespace(id="a", version=1, config=AgentConfig())
    scenarios = [
        {"id": "normal", "caller": "shopper"},
        {"id": "silent", "caller": "shopper", "lines": [""]},
        {"id": "greeting", "caller": "shopper", "opens_with": "Hello?"},
        {"id": "barge", "caller": "shopper", "interrupt": {"line": "Stop!"}},
    ]
    plan = Suite(suite="mixed", agent_id="a", scenarios=scenarios)
    def result(agent, scenario, run, **kwargs):
        return SimpleNamespace(scenario=scenario.id, run=run)

    normal, stress = AsyncMock(side_effect=result), AsyncMock(side_effect=result)
    monkeypatch.setattr(suite, "run_voice_scenario", normal)
    monkeypatch.setattr(scripted, "run_scripted_scenario", stress)
    await suite.run_voice_suite(agent, plan, runs=1)
    assert [c.args[1].id for c in normal.await_args_list] == ["normal"]
    assert {c.args[1].id for c in stress.await_args_list} == {"silent", "greeting", "barge"}
