from pipecat.frames.frames import LLMFullResponseStartFrame, LLMTextFrame
from pipecat.processors.frame_processor import FrameDirection

from app.agent.sanitizer import SpeechSanitizer, clean_chunk, is_noise_transcript, limit_reply


def run(chunks):
    depth, out = 0, []
    for c in chunks:
        text, depth = clean_chunk(c, depth)
        out.append(text)
    return "".join(out)


def test_leaked_tool_call_is_removed_across_chunks():
    chunks = ["What's the party size? ", '{"name":"reserve', '_table","arguments":{"name":"John",', '"party_size":4}}', " Thanks."]
    assert run(chunks) == "What's the party size?  Thanks."


def test_dot_runs_and_control_tokens():
    assert run(["Okay.............. ", "<|channel|>sure"]) == "Okay. sure"
    assert run(["Nine A M. Is that ok?"]) == "Nine A M. Is that ok?"


def test_noise_transcripts_are_dropped_but_real_answers_kept():
    for junk in ["3.", "6.", "", "...", "Uh.", "hmm um", "12"]:
        assert is_noise_transcript(junk), junk
    for real in ["Yes.", "No.", "1988.", "The first one works.", "Ok", "Monday"]:
        assert not is_noise_transcript(real), real


def test_reply_stops_at_first_question():
    kept, done = limit_reply("Could you spell it? Also your phone number?", "")
    assert kept == "Could you spell it?" and done


def test_questions_allowed_when_one_question_is_off():
    kept, done = limit_reply("Could you spell it? Also your phone number?", "", one_question=False)
    assert kept == "Could you spell it? Also your phone number?" and not done


def test_reply_capped_at_sentence_after_max_words():
    said = " ".join(["word"] * 34)
    kept, done = limit_reply(" more words here. And another sentence", said, max_words=35)
    assert kept == " more words here." and done
    kept, done = limit_reply("Dr. Patel sees clients on Monday", "", max_words=35)
    assert kept == "Dr. Patel sees clients on Monday" and not done


def test_zero_max_words_means_no_cap():
    long = " ".join(["word"] * 200) + ". More."
    kept, done = limit_reply(long, "", max_words=0, one_question=False)
    assert kept == long and not done


async def test_sanitizer_uses_call_config_limits():
    pushed = []
    sanitizer = SpeechSanitizer(max_words=3, one_question=False)

    async def capture(frame, direction=FrameDirection.DOWNSTREAM):
        pushed.append(frame)

    sanitizer.push_frame = capture
    for frame in [LLMFullResponseStartFrame(), LLMTextFrame("One two three four. "), LLMTextFrame("Dropped.")]:
        await sanitizer.process_frame(frame, FrameDirection.DOWNSTREAM)
    texts = [f.text for f in pushed if isinstance(f, LLMTextFrame)]
    assert texts == ["One two three four."]


def test_hindi_sentence_boundary_enforces_spoken_word_cap():
    assert limit_reply(" ठीक है। अगला वाक्य।", "जी", max_words=3) == (" ठीक है।", True)


async def test_late_interim_cannot_cancel_a_reply_but_fresh_barge_in_still_works():
    from pipecat.frames.frames import (
        InterimTranscriptionFrame, TranscriptionFrame, UserStoppedSpeakingFrame, VADUserStartedSpeakingFrame,
    )
    from app.agent.sanitizer import TranscriptFilter

    filt = TranscriptFilter()
    received = []

    async def capture(frame, direction):
        if hasattr(frame, "text"):
            received.append(frame.text)

    filt.push_frame = capture

    async def send(text, cls=InterimTranscriptionFrame):
        await filt.process_frame(cls(text=text, user_id="", timestamp=""), FrameDirection.DOWNSTREAM)

    await send("पहले")
    await filt.process_frame(UserStoppedSpeakingFrame(), FrameDirection.UPSTREAM)
    await send("stale partial")
    await send("3.", TranscriptionFrame)
    await send("real final", TranscriptionFrame)
    await filt.process_frame(VADUserStartedSpeakingFrame(), FrameDirection.UPSTREAM)
    await send("रुकिए ज़रा")
    await send("uh")
    await send("4.", TranscriptionFrame)
    await send("१२।", TranscriptionFrame)
    assert received == ["पहले", "real final", "रुकिए ज़रा", "4.", "१२।"]


async def test_endpointed_final_only_skips_stt_wait_after_vad_stops():
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from pipecat.frames.frames import TranscriptionFrame, VADUserStartedSpeakingFrame, VADUserStoppedSpeakingFrame
    from app.agent.sanitizer import TranscriptFilter

    filt = TranscriptFilter()
    filt.push_frame = AsyncMock()

    async def final(speech_final=True):
        result = SimpleNamespace(is_final=True, speech_final=speech_final)
        frame = TranscriptionFrame("hello", "user", "", result=result)
        await filt.process_frame(frame, FrameDirection.DOWNSTREAM)
        return frame.finalized

    await filt.process_frame(VADUserStartedSpeakingFrame(), FrameDirection.UPSTREAM)
    assert not await final()
    await filt.process_frame(VADUserStoppedSpeakingFrame(), FrameDirection.UPSTREAM)
    assert not await final(False)
    assert await final()
    await filt.process_frame(VADUserStartedSpeakingFrame(), FrameDirection.UPSTREAM)
    assert not await final()


async def test_a_cut_reply_tells_the_tts_to_speak_what_it_has():
    """Nothing follows the kept "?" for the TTS to confirm the sentence with,
    so without ReplyCutFrame the question waited for the LLM to finish the
    part that's dropped (a median 0.6 s)."""
    from app.agent.first_clause import ReplyCutFrame

    async def frames(sanitizer, chunks):
        pushed = []

        async def capture(frame, direction=FrameDirection.DOWNSTREAM):
            pushed.append(frame)

        sanitizer.push_frame = capture
        for frame in [LLMFullResponseStartFrame(), *map(LLMTextFrame, chunks)]:
            await sanitizer.process_frame(frame, FrameDirection.DOWNSTREAM)
        return [type(f).__name__ if not isinstance(f, LLMTextFrame) else f.text for f in pushed]

    cut = await frames(SpeechSanitizer(), ["आप Rahul जी ", "हैं क्या? मैं ", "order के बारे में"])
    assert cut == ["LLMFullResponseStartFrame", "आप Rahul जी ", "हैं क्या?", ReplyCutFrame.__name__]
    whole = await frames(SpeechSanitizer(), ["जी, ठीक है।"])
    assert ReplyCutFrame.__name__ not in whole
