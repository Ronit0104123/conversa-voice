from pipecat.frames.frames import (
    LLMFullResponseEndFrame,
    LLMFullResponseStartFrame,
    LLMTextFrame,
    TTSSpeakFrame,
    UserStartedSpeakingFrame,
    UserStoppedSpeakingFrame,
    VADUserStartedSpeakingFrame,
    VADUserStoppedSpeakingFrame,
)
import time

from pipecat.tests.utils import SleepFrame, run_test

from app.agent.acknowledge import MIN_AFTER_TURN_SECS, QuickAcknowledgment, awaiting_reply, drop_leading
from app.agent.fillers import fixed_lines
from app.agents.schema import AgentConfig
from app.core.call_record import CallRecord

ACK = "जी,"
DELAY = 0.05  # with no VAD stop seen, counted from the turn's end
LATE = MIN_AFTER_TURN_SECS + DELAY + 0.1


async def _heard(frames, record=None):
    """What reaches the TTS, in order: ("say", text) for TTSSpeakFrame, ("llm", text) for reply text."""
    down, _ = await run_test(QuickAcknowledgment(ACK, DELAY, record), frames_to_send=frames)
    out = []
    for f in down:
        if isinstance(f, TTSSpeakFrame):
            out.append(("say", f.text))
        elif isinstance(f, LLMTextFrame):
            out.append(("llm", f.text))
    return out


def _reply(*tokens):
    return [LLMFullResponseStartFrame(), *(LLMTextFrame(t) for t in tokens), LLMFullResponseEndFrame()]


def test_drop_leading_only_drops_the_bare_word():
    assert drop_leading(ACK, "जी, आपका order Thursday को आएगा।") == "आपका order Thursday को आएगा।"
    assert drop_leading(ACK, "जी आपका order") == "आपका order"
    assert drop_leading(ACK, "जी हाँ, हो गया।") == "हाँ, हो गया।"
    assert drop_leading(ACK, "जीत गए।") == "जीत गए।"
    assert drop_leading(ACK, "आपका order") == "आपका order"
    assert drop_leading(ACK, "जी।") == "जी।"  # nothing would be left to say
    assert drop_leading("", "जी, ठीक है") == "जी, ठीक है"


async def test_a_slow_reply_is_acknowledged_first_without_repeating_it():
    record = CallRecord("c")
    heard = await _heard([UserStoppedSpeakingFrame(), SleepFrame(LATE), *_reply("जी", ",", " आपका", " order")], record)
    assert heard[0] == ("say", ACK)
    assert "".join(t for kind, t in heard[1:] if kind == "llm") == "आपका order"
    line = record.transcript[-1]
    assert line["text"] == ACK and line["data"]["filler"]


async def test_a_reply_that_starts_in_time_is_not_acknowledged():
    heard = await _heard([UserStoppedSpeakingFrame(), *_reply("जी", ", आपका order"), SleepFrame(LATE)])
    assert ("say", ACK) not in heard
    assert "".join(t for _, t in heard) == "जी, आपका order"


async def test_a_direct_reply_is_not_acknowledged():
    heard = await _heard([UserStoppedSpeakingFrame(), TTSSpeakFrame("क्या आप बता सकते हैं?"), SleepFrame(LATE)])
    assert heard == [("say", "क्या आप बता सकते हैं?")]


async def test_the_caller_speaking_again_cancels_it():
    heard = await _heard([UserStoppedSpeakingFrame(), UserStartedSpeakingFrame(), SleepFrame(LATE)])
    assert heard == []


async def test_nothing_is_said_over_the_agent():
    processor = QuickAcknowledgment(ACK, DELAY)
    processor._bot_speaking = True  # set by the upstream BotStartedSpeakingFrame
    down, _ = await run_test(processor, frames_to_send=[UserStoppedSpeakingFrame(), SleepFrame(LATE)])
    assert not any(isinstance(f, TTSSpeakFrame) for f in down)


async def test_a_filler_after_the_acknowledgment_drops_its_repeat():
    heard = await _heard([UserStoppedSpeakingFrame(), SleepFrame(LATE), TTSSpeakFrame("जी, एक second।")])
    assert heard == [("say", ACK), ("say", "एक second।")]


async def test_a_reply_not_starting_with_the_word_is_unchanged():
    heard = await _heard([UserStoppedSpeakingFrame(), SleepFrame(LATE), *_reply("आप", "का order")])
    assert heard[0] == ("say", ACK)
    assert "".join(t for kind, t in heard[1:]) == "आपका order"


def test_the_acknowledgment_is_prepared_with_the_fixed_lines():
    config = AgentConfig()
    assert ACK not in fixed_lines(config)
    config.call.acknowledgment = ACK
    assert fixed_lines(config)[0] == ACK


async def test_the_wait_counts_from_the_end_of_speech():
    # The caller stopped 0.3 s ago: with a 0.5 s delay, 0.2 s are left.
    processor = QuickAcknowledgment(ACK, 0.5)
    stopped = VADUserStoppedSpeakingFrame(stop_secs=0.2, timestamp=time.time() - 0.1)
    down, _ = await run_test(processor, frames_to_send=[stopped, UserStoppedSpeakingFrame(), SleepFrame(0.1)])
    assert not any(isinstance(f, TTSSpeakFrame) for f in down)  # not yet
    processor = QuickAcknowledgment(ACK, 0.5)
    stopped = VADUserStoppedSpeakingFrame(stop_secs=0.2, timestamp=time.time() - 0.1)
    down, _ = await run_test(processor, frames_to_send=[stopped, UserStoppedSpeakingFrame(), SleepFrame(0.35)])
    assert [f.text for f in down if isinstance(f, TTSSpeakFrame)] == [ACK]


async def test_a_reply_that_needs_no_llm_always_goes_first():
    # Speech ended long ago, yet the turn's own end still gets MIN_AFTER_TURN_SECS.
    stopped = VADUserStoppedSpeakingFrame(stop_secs=0.2, timestamp=time.time() - 5)
    heard = await _heard([stopped, UserStoppedSpeakingFrame(), SleepFrame(0.02), TTSSpeakFrame("क्यों cancel करना है?"), SleepFrame(LATE)])
    assert heard == [("say", "क्यों cancel करना है?")]


async def test_any_new_speech_cancels_it():
    heard = await _heard([UserStoppedSpeakingFrame(), VADUserStartedSpeakingFrame(), SleepFrame(LATE)])
    assert heard == []


async def test_an_unsure_turn_end_is_not_acknowledged():
    down, _ = await run_test(QuickAcknowledgment(ACK, DELAY, sure=lambda: False), frames_to_send=[UserStoppedSpeakingFrame(), SleepFrame(LATE)])
    assert not any(isinstance(f, TTSSpeakFrame) for f in down)


def test_only_a_caller_waiting_for_an_answer_is_acknowledged():
    for text in ("हां, confirm कर दो.", "मुझे order cancel करना है.", "मैं order cancel करना चाहता हूं.",
                 "रुको रुको, मैंने कोई order नहीं किया है.", "बताइए, क्या मदद चाहिए?", "क्या? फिर से बोलिए",
                 "हां, order confirm कर दो please.", "मुझे running shoes चाहिए."):
        assert awaiting_reply(text), text
    for text in ("हां, order confirm कर दीजिए.", "Friday ठीक रहेगा.", "मुझे कारण बताने की ज़रूरत नहीं है.",
                 "ठीक है, कोई और बात नहीं.", "हां, मैं order confirm करता हूं.", "ठीक है, धन्यवाद.", "", "कर दो ना जल्दी से भाई", "Who is this?"):
        assert not awaiting_reply(text), text
