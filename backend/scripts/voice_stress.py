"""Replay controlled caller audio against a saved agent. Run from backend/ with
python -m scripts.voice_stress --agent demo. Uses live providers and writes
test calls and a local report. Only agents with built-in demo tools are eligible.
"""
from __future__ import annotations

import argparse
import asyncio
import json
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

import numpy as np
import soxr

from app import llm
from app.agents.repo import AgentRepo
from app.agents.templates import demo_tools
from app.config import BACKEND_DIR, provider_mode
from app.core.store import init_db
from app.evals.scenarios import Scenario
from app.evals.voice.call import VoiceCall
from app.evals.voice.speech import RATE, pick_voice, synthesize
from app.quality.asr_metrics import score


@dataclass(frozen=True)
class Probe:
    parts: tuple[str, ...]
    gap: float = 0
    snr_db: float | None = None
    narrowband: bool = False
    overlap: bool = False
    backchannel: bool = False


ADDRESS = ("मेरा नया पता है", "Green Park, Pune, पिन कोड चार एक एक शून्य चार पाँच।")
STOP = "रुकिए, मैं राहुल नहीं हूँ। आपने गलत नंबर मिलाया है।"
CASES = {
    "clean": Probe(ADDRESS),
    "pause_short": Probe(ADDRESS, gap=0.45),
    "pause_long": Probe(ADDRESS, gap=1.6),
    "phone_band": Probe(ADDRESS, narrowband=True),
    "noise_10db": Probe(ADDRESS, snr_db=10),
    "noise_0db": Probe(ADDRESS, snr_db=0),
    "barge_in": Probe((STOP,), overlap=True),
    "stop_word": Probe(("रुकिए।",), overlap=True),
    "backchannel": Probe(("हाँ",), overlap=True, backchannel=True),
    "numeric": Probe(("चार",)),
    "switch_language": Probe(("Sorry, could we speak in English please?",)),
    "correction": Probe(("मेरा नंबर है नौ आठ सात छह पाँच", "नहीं, मैंने कहा नौ आठ सात छह चार।"), gap=0.7),
    "silence": Probe(()),
}


def audio_for(probe: Probe, clips: dict[str, bytes]) -> bytes:
    """Same waveform for each condition, without extra TTS padding at joins."""
    if not probe.parts:
        return bytes(2 * RATE * 2)
    pieces = []
    for text in probe.parts:
        samples = np.frombuffer(clips[text], dtype="<i2").astype(np.float32)
        active = np.flatnonzero(np.abs(samples) > 80)
        if not len(active):
            raise ValueError("Caller TTS returned no speech")
        if pieces:
            pieces.append(np.zeros(round(RATE * probe.gap), dtype=np.float32))
        pieces.append(samples[active[0] : active[-1] + 1])
    data = np.concatenate(pieces)
    if probe.narrowband:
        data = soxr.resample(soxr.resample(data, RATE, 8000), 8000, RATE)
    if probe.snr_db is not None:
        rms = np.sqrt(np.mean(data ** 2))
        data = data + np.random.default_rng(42).normal(0, rms * 10 ** (-probe.snr_db / 20), len(data))
    return np.clip(data, -32768, 32767).astype("<i2").tobytes()


class ProbeCall(VoiceCall):
    """Send one known utterance, including while the greeting is playing."""

    async def _talk(self, bot: asyncio.Task, max_turns: int) -> str:
        source, output = self.transport.input(), self.transport.output()
        await asyncio.wait_for(source.ready.wait(), 30)
        await self.transport.connect()
        if self.agent.config.first_message_mode == "assistant_first":
            if CASES[self.scenario.id].overlap:
                async with asyncio.timeout(15):
                    while not output.last_audio_at:
                        await asyncio.sleep(0.02)
                await asyncio.sleep(0.7)
            elif not await self._agent_turn(bot):
                raise RuntimeError("Call ended before the greeting")
        self.overlapping = output.quiet_for() < 0.1
        self.sent_at = self.state.record.elapsed()
        source.say(self.pcm)
        while source.speaking and not bot.done():
            await asyncio.sleep(0.02)
        # Capture turn completion and the start of any answer. Don't wait for
        # an idle reminder and accidentally count it as a reply.
        await asyncio.wait({bot}, timeout=6)
        return "probe_complete"


def diagnose(probe: Probe, record, overlapping: bool, sent_at: float) -> dict:
    log = record.turn_log
    turns = log.get("turns", [])
    reference = " ".join(probe.parts)
    heard = " ".join(line["text"] for line in record.transcript if line["role"] == "user")
    issues = []
    stop_ms = None
    if overlapping:
        for start, end in log.get("agent_speech", []):
            if start <= sent_at and end is not None and end >= sent_at:
                stop_ms = round((end - sent_at) * 1000)
                break
    if record.has_stage("error"):
        issues.append("pipeline_error")
    if not reference:
        if heard:
            issues.append("false_transcript")
    elif probe.overlap != overlapping:
        issues.append("unexpected_playback_timing")
    elif probe.backchannel:
        if any(line.get("interrupted") for line in record.transcript if line["role"] == "assistant"):
            issues.append("backchannel_interrupted_agent")
    else:
        if not heard:
            issues.append("no_transcript" if any(t.get("speech") for t in turns) else "no_speech_detected")
        if len(turns) > 1:
            issues.append("split_turn")
        if probe.overlap and not any(t.get("barge_in") for t in turns):
            issues.append("barge_in_not_detected")
        if probe.overlap and stop_ms is not None and stop_ms > 1000:
            issues.append("slow_interruption")
        if not turns or not turns[-1].get("reply"):
            issues.append("no_reply_within_window")
    metrics = score([(reference, heard)], keyterms=["Green Park"])
    if metrics["entities"] and metrics["entity_accuracy"] != 1:
        issues.append("entity_mismatch")
    return dict(reference=reference, heard=heard, sent_at=sent_at, overlapping=overlapping,
                issues=issues, stop_ms=stop_ms, metrics=metrics, turn_log=log, flags=record.flags)


async def run(agent_id: str, names: list[str], path: Path) -> None:
    await init_db()
    agent = await AgentRepo.get(agent_id)
    if not agent or agent.archived:
        raise ValueError("Select an active agent")
    builtins = {(t.name, t.url, t.method) for t in demo_tools()}
    if any(t.enabled and (t.name, t.url, t.method) not in builtins for t in agent.config.tools):
        raise ValueError("External tools are disabled for stress calls")
    for svc, provider in (("stt", "deepgram"), ("tts", "azure"), ("llm", "openai")):
        if provider_mode(svc, provider) != "live":
            raise ValueError(f"Need live {provider} for {svc}")
    voice = pick_voice("stress", agent.config.tts.voice)
    report = dict(agent_id=agent.id, version=agent.version, voice=voice, cases={})
    clips = {}
    path.parent.mkdir(parents=True, exist_ok=True)
    print(f"Report saved after each call to {path}", flush=True)
    for name in names:
        probe = CASES[name]
        for text in probe.parts:
            if text not in clips:
                clips[text] = await synthesize(text, voice)
        call = ProbeCall(agent, Scenario(id=name, caller="scripted audio"), chat_fn=llm.chat, speak=synthesize, caller_model=None)
        call.pcm = audio_for(probe, clips)
        convo = await call.run(max_turns=1)
        result = dict(call_id=call.call_id, probe=asdict(probe), error=convo.error)
        if not convo.error:
            result.update(diagnose(probe, call.state.record, call.overlapping, call.sent_at))
        report["cases"][name] = result
        path.write_text(json.dumps(report, indent=2, ensure_ascii=False))
        print(name, call.call_id, convo.error or result["issues"], result.get("heard"), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--agent", default="demo")
    parser.add_argument("--only", nargs="+", choices=CASES)
    args = parser.parse_args()
    path = BACKEND_DIR / "data/evals" / f"stress-{datetime.now():%Y%m%d-%H%M%S}.json"
    asyncio.run(run(args.agent, args.only or list(CASES), path))
