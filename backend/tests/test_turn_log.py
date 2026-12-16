from pipecat.frames.frames import (
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
    FunctionCallInProgressFrame,
    FunctionCallResultFrame,
    MetricsFrame,
    TranscriptionFrame,
    UserStartedSpeakingFrame,
    UserStoppedSpeakingFrame,
    VADUserStartedSpeakingFrame,
    VADUserStoppedSpeakingFrame,
)
from pipecat.metrics.metrics import TTFBMetricsData, TurnMetricsData
from pipecat.observers.base_observer import FramePushed
from pipecat.processors.frame_processor import FrameDirection

from app.core.call_record import CallRecord
from app.quality.turn_log import TurnLog, TurnLogObserver


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def _observer(end_of_turn="smart_turn"):
    clock = Clock()
    record = CallRecord("c1")
    return TurnLogObserver(record, end_of_turn, clock=clock), clock, record


def _recorded_observer():
    clock = Clock()
    record = CallRecord("c1")
    return TurnLogObserver(record, recorded=True, clock=clock), clock, record


async def push(obs, clock, t, frame):
    clock.t = t
    await obs.on_push_frame(FramePushed(source=None, destination=None, frame=frame, direction=FrameDirection.DOWNSTREAM, timestamp=0))


def prediction(complete, p):
    return MetricsFrame(data=[TurnMetricsData(processor="BaseSmartTurn", is_complete=complete, probability=p, e2e_processing_time_ms=12)])


async def test_a_turn_with_a_mid_sentence_pause_and_a_reply():
    obs, clock, record = _observer()
    await push(obs, clock, 2.3, VADUserStartedSpeakingFrame(start_secs=0.2))  # speech began at 2.1
    await push(obs, clock, 2.3, UserStartedSpeakingFrame())
    await push(obs, clock, 3.25, VADUserStoppedSpeakingFrame(stop_secs=0.2))  # paused at 3.05
    await push(obs, clock, 3.27, prediction(False, 0.18))
    await push(obs, clock, 3.8, VADUserStartedSpeakingFrame(start_secs=0.2))
    await push(obs, clock, 5.62, VADUserStoppedSpeakingFrame(stop_secs=0.2))
    await push(obs, clock, 5.63, prediction(True, 0.91))
    await push(obs, clock, 5.64, TranscriptionFrame(text="haan ji, address wahi hai", user_id="", timestamp=""))
    await push(obs, clock, 5.7, UserStoppedSpeakingFrame())
    await push(obs, clock, 6.31, BotStartedSpeakingFrame())
    await push(obs, clock, 9.8, BotStoppedSpeakingFrame())

    turn = record.turn_log["turns"][0]
    assert turn["speech"] == [[2.1, 3.05], [3.6, 5.42]]
    # heard_until: the VAD stop, the end of the audio Smart Turn judged
    assert turn["predictions"] == [
        {"at": 3.27, "complete": False, "p": 0.18, "heard_until": 3.25},
        {"at": 5.63, "complete": True, "p": 0.91, "heard_until": 5.62},
    ]
    assert "clock" not in record.turn_log  # not recorded: times aren't file positions
    assert turn["end"] == 5.7 and turn["ended_by"] == "model"
    assert turn["text"] == "haan ji, address wahi hai"
    assert turn["reply"] == [6.31, 9.8] and turn["barge_in"] is False and turn["index"] == 0
    assert record.turn_log["agent_speech"] == [[6.31, 9.8]]


async def test_wait_cap_and_silence_endings():
    obs, clock, record = _observer()
    await push(obs, clock, 1.0, VADUserStartedSpeakingFrame(start_secs=0.0))
    await push(obs, clock, 2.0, VADUserStoppedSpeakingFrame(stop_secs=0.0))
    await push(obs, clock, 2.01, prediction(False, 0.3))
    await push(obs, clock, 3.0, UserStoppedSpeakingFrame())  # the 1 s cap ran out
    assert record.turn_log["turns"][0]["ended_by"] == "wait_cap"

    obs, clock, record = _observer("silence")
    await push(obs, clock, 1.0, VADUserStartedSpeakingFrame())
    await push(obs, clock, 2.0, VADUserStoppedSpeakingFrame())
    await push(obs, clock, 2.6, UserStoppedSpeakingFrame())
    assert record.turn_log["turns"][0]["ended_by"] == "silence"


async def test_barge_in_is_marked_and_the_interrupted_reply_is_closed():
    obs, clock, record = _observer()
    await push(obs, clock, 0.5, BotStartedSpeakingFrame())  # the greeting
    await push(obs, clock, 1.5, VADUserStartedSpeakingFrame())  # caller talks over it
    await push(obs, clock, 1.6, BotStoppedSpeakingFrame())  # interrupted
    await push(obs, clock, 2.5, VADUserStoppedSpeakingFrame())
    await push(obs, clock, 2.6, prediction(True, 0.8))
    await push(obs, clock, 2.6, UserStoppedSpeakingFrame())
    turn = record.turn_log["turns"][0]
    assert turn["barge_in"] is True and "reply" not in turn
    assert record.turn_log["agent_speech"] == [[0.5, 1.6]]


async def test_tools_attach_to_the_turn_being_answered():
    obs, clock, record = _observer()
    await push(obs, clock, 1.0, VADUserStartedSpeakingFrame())
    await push(obs, clock, 2.0, VADUserStoppedSpeakingFrame())
    await push(obs, clock, 2.1, UserStoppedSpeakingFrame())
    await push(obs, clock, 2.8, FunctionCallInProgressFrame(function_name="update_order", tool_call_id="t1", arguments={}))
    await push(obs, clock, 2.9, FunctionCallInProgressFrame(function_name="update_order", tool_call_id="t1", arguments={}))
    await push(obs, clock, 3.4, FunctionCallResultFrame(function_name="update_order", tool_call_id="t1", arguments={}, result={}))
    await push(obs, clock, 3.9, BotStartedSpeakingFrame())
    assert record.turn_log["turns"][0]["tools"] == [{"name": "update_order", "start": 2.8, "end": 3.4}]
    assert record.turn_log["turns"][0]["reply"] == [3.9, None]


async def test_duplicate_frames_and_other_metrics_are_ignored():
    obs, clock, record = _observer()
    start = VADUserStartedSpeakingFrame()
    await push(obs, clock, 1.0, start)
    await push(obs, clock, 1.5, start)  # the same frame on its next hop
    await push(obs, clock, 1.6, BotStartedSpeakingFrame())
    await push(obs, clock, 1.6, BotStartedSpeakingFrame())  # the upstream copy
    await push(obs, clock, 1.7, MetricsFrame(data=[TTFBMetricsData(processor="LLM", value=0.4)]))
    await push(obs, clock, 2.0, VADUserStoppedSpeakingFrame())
    await push(obs, clock, 2.1, UserStoppedSpeakingFrame())
    turn = record.turn_log["turns"][0]
    assert turn["speech"] == [[1.0, 2.0]] and turn["predictions"] == []


async def test_hangup_mid_turn_closes_open_speech():
    obs, clock, record = _observer()
    await push(obs, clock, 1.0, VADUserStartedSpeakingFrame())
    clock.t = 4.0
    obs.close()
    turn = record.turn_log["turns"][0]
    assert turn["speech"] == [[1.0, 4.0]] and turn["end"] is None and turn["ended_by"] == "hangup"


def test_turn_log_is_saved_with_the_call():
    record = CallRecord("c1")
    log = TurnLog()
    log.caller_started(1.0)
    log.caller_stopped(2.0)
    log.turn_ended(2.2)
    record.turn_log = log.snapshot()
    assert record.fields()["turn_log"]["turns"][0]["end"] == 2.2


async def test_recorded_calls_log_nothing_before_the_recording_starts():
    obs, clock, record = _recorded_observer()
    await push(obs, clock, 0.5, VADUserStartedSpeakingFrame())  # services still connecting
    await push(obs, clock, 0.9, VADUserStoppedSpeakingFrame())
    await push(obs, clock, 1.0, UserStoppedSpeakingFrame())
    obs.close()
    assert record.turn_log == {} and not record.clock_started
    record.mark_clock()  # the recorder's first sample
    await push(obs, clock, 2.0, VADUserStartedSpeakingFrame())
    await push(obs, clock, 3.0, VADUserStoppedSpeakingFrame())
    await push(obs, clock, 3.1, UserStoppedSpeakingFrame())
    assert record.turn_log["turns"][0]["speech"] == [[2.0, 3.0]]
    assert record.turn_log["clock"] == "recording"


def test_heard_until_finds_the_verdicts_audio_end():
    from app.quality.turn_log import heard_until, on_recording_clock

    turn = {"predictions": [{"at": 3.27, "complete": False, "p": 0.1, "heard_until": 3.25}, {"at": 5.63, "complete": True, "p": 0.9}]}
    assert heard_until(turn, 3.27) == 3.25
    assert heard_until(turn, 5.63) == 5.63  # older logs: fall back to the verdict time
    assert heard_until({}, 4.0) == 4.0
    assert on_recording_clock({"clock": "recording"}) and not on_recording_clock({}) and not on_recording_clock(None)


async def test_reply_text_is_what_the_agent_spoke_after_the_turn():
    from pipecat.frames.frames import TTSTextFrame

    obs, clock, record = _observer()
    await push(obs, clock, 0.2, TTSTextFrame("Namaste!", aggregated_by="sentence"))  # the greeting: no turn yet
    await push(obs, clock, 1.0, VADUserStartedSpeakingFrame())
    await push(obs, clock, 2.0, VADUserStoppedSpeakingFrame())
    await push(obs, clock, 2.1, UserStoppedSpeakingFrame())
    await push(obs, clock, 2.5, TTSTextFrame("Theek hai,", aggregated_by="word"))
    await push(obs, clock, 2.6, BotStartedSpeakingFrame())
    await push(obs, clock, 2.7, TTSTextFrame(" order confirm", aggregated_by="word"))
    await push(obs, clock, 3.5, BotStoppedSpeakingFrame())
    await push(obs, clock, 3.6, TTSTextFrame("late", aggregated_by="word"))  # after the reply: ignored
    assert record.turn_log["turns"][0]["reply_text"] == "Theek hai, order confirm"
