from types import SimpleNamespace
from unittest.mock import AsyncMock

from pipecat.services.azure.tts import AzureTTSService

from app.agent.first_clause import FirstClauseTextAggregator, speak_first_clause_early
from app.agent.azure_tts import WarmAzureTTSService


async def chunks(agg, text, token_size=3):
    """What the TTS gets for a reply the LLM streams a few characters at a time."""
    out = []
    for i in range(0, len(text), token_size):
        out += [a.text async for a in agg.aggregate(text[i : i + token_size])]
    rest = await agg.flush()
    return out + ([rest.text] if rest else [])


async def test_the_first_clause_goes_ahead_of_its_sentence():
    agg = FirstClauseTextAggregator()
    reply = "जी राहुल, आपके नाम एक order है, जो cash on delivery है। ये आपके पते पर आएगा, ठीक है?"
    assert await chunks(agg, reply) == [
        "जी राहुल,",
        "आपके नाम एक order है, जो cash on delivery है।",  # later commas don't split
        "ये आपके पते पर आएगा, ठीक है?",
    ]


async def test_a_one_word_opener_stays_with_its_sentence():
    assert await chunks(FirstClauseTextAggregator(), "जी, एक second। मैं देखती हूं।") == ["जी, एक second।", "मैं देखती हूं।"]


async def test_a_comma_inside_a_number_isnt_a_clause():
    assert await chunks(FirstClauseTextAggregator(), "कीमत ₹1,299 है। ठीक है?") == ["कीमत ₹1,299 है।", "ठीक है?"]


async def test_a_short_first_sentence_is_the_first_chunk():
    assert await chunks(FirstClauseTextAggregator(), "ठीक है। आपका order, confirm हो गया।") == ["ठीक है।", "आपका order, confirm हो गया।"]


async def test_every_reply_and_every_interrupted_reply_starts_over():
    agg = FirstClauseTextAggregator()
    assert (await chunks(agg, "जी राहुल, सब ठीक है।"))[0] == "जी राहुल,"
    assert (await chunks(agg, "जी सर, आपका order आ गया।"))[0] == "जी सर,"
    [_ async for _ in agg.aggregate("नमस्ते जी")]
    await agg.handle_interruption()
    assert (await chunks(agg, "अच्छा जी, बताइए।"))[0] == "अच्छा जी,"


def test_the_tts_uses_it_and_keeps_its_language():
    tts = WarmAzureTTSService(
        api_key="k", region="centralindia", settings=AzureTTSService.Settings(voice="hi-IN-SwaraNeural", language="hi-IN")
    )
    language = tts._text_aggregator.language
    speak_first_clause_early(tts)
    assert isinstance(tts._text_aggregator, FirstClauseTextAggregator)
    assert tts._text_aggregator.language == language


async def test_held_text_is_spoken_when_the_reply_is_cut():
    from app.agent.first_clause import speak_held_text

    spoken = []
    tts = SimpleNamespace(
        _text_aggregator=FirstClauseTextAggregator(),
        stop_text_aggregation_metrics=AsyncMock(),
        _push_tts_frames=AsyncMock(side_effect=lambda frame: spoken.append(frame.text)),
    )
    held = [a async for a in tts._text_aggregator.aggregate("आप Rahul जी हैं क्या?")]
    assert held == []  # waiting for a character after "?" that won't come
    await speak_held_text(tts)
    assert spoken == ["आप Rahul जी हैं क्या?"]
    await speak_held_text(tts)  # nothing left: nothing sent
    assert spoken == ["आप Rahul जी हैं क्या?"]
