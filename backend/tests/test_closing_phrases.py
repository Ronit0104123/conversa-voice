"""Common Hindi sign-offs count as the caller being done (the end_call guard).

Found by the stress suite (evals/stress/cod.yaml): "नहीं, कुछ और मदद नहीं
चाहिए" didn't count, so the guard refused end_call; the agent said bye,
waited for the caller, and said bye again.
"""
import pytest

from app.agent import tools


@pytest.mark.parametrize("text", [
    "नहीं, कुछ और मदद नहीं चाहिए.", "नहीं, और कुछ नहीं चाहिए", "nahi kuch nahi chahiye",
    "बहुत धन्यवाद. आपका भी दिन शुभ हो.", "धन्यवाद आपको भी शुभ दिन.", "Thanks, you too!", "फिर मिलते हैं.",
])
def test_nothing_more_and_wishing_back_mean_the_caller_is_done(text):
    assert tools.caller_is_done(text)


@pytest.mark.parametrize("text", ["मुझे कुछ और मदद चाहिए", "कुछ नहीं चाहिए, बस cancel कर दो", "नहीं, मैंने कहा Friday", "ठीक है,"])
def test_requests_and_corrections_still_dont(text):
    assert not tools.caller_is_done(text)
