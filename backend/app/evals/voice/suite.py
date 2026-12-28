"""A suite run as voice calls: every scenario through the agent's real pipeline."""
from __future__ import annotations

import os
from typing import List, Optional

from app import llm
from app.agents.repo import AgentRecord
from app.evals.runner import RunResult, SuiteReport, pick, run_many
from app.evals.scenarios import Scenario, Suite, require_voice_support
from app.evals.simulator import ChatFn
from app.evals.voice.call import SpeakFn, run_voice_scenario
from app.evals.voice.speech import synthesize

# Each call runs in real time and loads its own VAD and Smart Turn models;
# a small machine may need one at a time (VOICE_TEST_CONCURRENCY=1).
CONCURRENCY = max(1, int(os.getenv("VOICE_TEST_CONCURRENCY") or 2))


def voice_model(config) -> str:
    """Prevent mixed model configurations from passing as one sweep."""
    from app.agent.order_model import MODEL, enabled

    primary = f"{config.llm.provider}:{config.llm.model}"
    return f"{primary} + groq:{MODEL}" if enabled(config) else primary


async def run_voice_suite(
    agent: AgentRecord,
    suite: Suite,
    *,
    runs: int,
    only: Optional[List[str]] = None,
    chat_fn: ChatFn = llm.chat,
    speak: SpeakFn = synthesize,
    on_result=None,
) -> SuiteReport:
    require_voice_support(pick(suite, only))
    config = agent.config
    report = SuiteReport(suite=suite.suite, agent=f"agent:{agent.id} v{agent.version}", model=voice_model(config))

    async def play(scenario: Scenario, run: int) -> RunResult:
        # Studio accepts the same voice scripts as the CLI. Don't silently
        # substitute a free-form caller when the suite requests an interruption.
        play_call = run_voice_scenario
        if scenario.lines or scenario.opens_with or scenario.interrupt:
            from app.evals.voice.scripted import run_scripted_scenario

            play_call = run_scripted_scenario
        return await play_call(agent, scenario, run, max_turns=suite.max_turns, chat_fn=chat_fn, speak=speak)

    report.runs = await run_many(pick(suite, only), runs, play, concurrency=CONCURRENCY, on_result=on_result)
    return report
