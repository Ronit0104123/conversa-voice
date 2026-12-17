"""Handle explicit wrong recipients and pauses before dictated order details.

A guard for common English and Hindi denials, not identity verification. Once
matched, even a later "yes" to the callback question must not reach the model
with the order details and tools.
"""
from __future__ import annotations

import asyncio
import re

from pipecat.frames.frames import EagerEndOfTurnCancelFrame, EndWorkerFrame, Frame, LLMContextFrame, TTSSpeakFrame
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor

from app.agent.state import CallState
from app.agents.schema import AgentConfig

# "Wrong number" about this call: "आपने ग़लत नंबर मिलाया है", not "पिछली बार
# ग़लत नंबर पर call आया था".
_WRONG_NUMBER = re.compile(
    r"(?<!not )(?<!not the )(?<!isn['’]t the )\bwrong (?:number|person)\b|"
    r"(?:ग़?लत|galat) (?:नंबर|नम्बर|number) (?:मिलाया|मिला|लगाया|लगा|डायल|dial|milaya|lagaya|है|hai)", re.I
)
# Someone else says who they are: always a denial.
_RELATIVE = re.compile(
    r"\b(?:i am|i['’]m|this is) (?:his|her|[\w'-]+['’]s) (?:brother|sister|father|mother|wife|husband)\b|"
    r"(?:मैं|main) .{0,30}?(?:का|की|का ही|ka|ki|उसका|उसकी) (?:भाई|बहन|पति|पत्नी|bhai|behen|brother|sister)", re.I
)
# Someone is away. From whoever answers "is this Rahul?", that's a relative
# covering for him; from Rahul later on it's a reschedule ("Thursday को कोई घर
# पर नहीं है") or small talk. So only while the caller is answering the greeting.
_AWAY = re.compile(
    r"(?<!मैं )अभी (?:काम पर|ऑफिस में|office में) हैं?(?=[\s.,।]|$)|"
    r"(?:वो|वह|वे|[\u0900-\u097f]+) (?:यहाँ|यहां|घर पर) नहीं हैं?(?=[\s.,।]|$)", re.I
)
# (Not \b: Python doesn't count a trailing "ँ" as part of the word.)
_AFFIRM = re.compile(r"^\W*(?:जी )?(?:हाँ|हां|हा|haan|han|yes|yeah)(?=[\s,.!?।]|$)", re.I)
_HINDI = re.compile(r"[\u0900-\u097f]|\b(?:main|nahi|bhai|galat)\b", re.I)


def protected_customer(config: AgentConfig, variables: dict) -> str:
    if config.stay_on_task and variables.get("order_id") and any(t.enabled and t.name == "update_order" for t in config.tools):
        return (variables.get("customer_name") or "").strip()
    return ""


def wrong_recipient(text: str, customer: str, *, answering_greeting: bool = True) -> bool:
    """`answering_greeting`: the caller hasn't got past "is this Rahul?" yet,
    so someone being away means it isn't Rahul talking."""
    if not customer:
        return False
    if answering_greeting and not _AFFIRM.search(text) and _AWAY.search(text):
        return True
    name = re.escape(customer)
    return bool(_WRONG_NUMBER.search(text) or _RELATIVE.search(text) or re.search(
        rf"\b(?:i am|i['’]m|this is) not {name}(?!\w)|(?:मैं|main) {name} (?:नहीं|नही|nahi) (?:हूँ|हूं|hoon)|"
        rf"(?<!\w){name} (?:is (?:at work|unavailable|not (?:here|available))|(?:अभी )?(?:घर पर )?नहीं हैं)", text, re.I
    ))


def private_reply(messages: list, customer: str) -> tuple[str, bool] | None:
    """Ask once for a callback time and then close. Never redial in this call."""
    if not customer:
        return None
    # The caller is answering the greeting until the agent's next reply.
    said = [i for i, m in enumerate(messages) if m.get("role") == "assistant" and str(m.get("content") or "").strip()]
    greeting_answered_at = said[1] if len(said) > 1 else len(messages)
    for index, message in enumerate(messages):
        line = message.get("content")
        if message.get("role") != "user" or not isinstance(line, str):
            continue
        if not wrong_recipient(line, customer, answering_greeting=index < greeting_answered_at):
            continue
        hindi = _HINDI.search(line)
        question = "दोबारा कब कॉल करना ठीक रहेगा?" if hindi else "When would be a good time to call back?"
        # ASR can split "He's at work. I'm his brother." into separate
        # turns. An interrupted question isn't evidence of a callback answer.
        asked = any(
            m.get("role") == "assistant" and question.rstrip("?") in str(m.get("content"))
            for m in messages[index + 1 :]
        )
        if asked or _WRONG_NUMBER.search(line):
            return ("धन्यवाद, अलविदा।" if hindi else "Thank you. Goodbye!", True)
        return (question, False)
    return None


_UNFINISHED_DETAIL = re.compile(
    r"(?:^|\s)(?:address|पता|पिन कोड|pin ?code|phone number|फ़ोन नंबर|फोन नंबर) "
    r"(?:is|है|hai)[\s.,:।]*$", re.I
)


def unfinished_detail(messages: list) -> bool:
    """A caller has introduced a value and paused before dictating it."""
    if not messages or messages[-1].get("role") != "user":
        return False
    text = messages[-1].get("content")
    return isinstance(text, str) and bool(_UNFINISHED_DETAIL.search(text))


class OrderTurnGuard(FrameProcessor):
    def __init__(self, customer: str, state: CallState, can_end: bool):
        super().__init__()
        self.customer, self.state, self.can_end = customer, state, can_end

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        await super().process_frame(frame, direction)
        if isinstance(frame, LLMContextFrame) and direction == FrameDirection.DOWNSTREAM:
            messages = frame.context.get_messages()
            reply = private_reply(messages, self.customer)
            if frame.speculation and (reply or unfinished_detail(messages)):
                # Answered here, not by the model. The turn strategy normally
                # doesn't speculate these; if one gets through, withdraw it
                # so the committed turn takes the ordinary path below.
                await self.broadcast_frame(EagerEndOfTurnCancelFrame)
                return
            if reply:
                if self.state.ending:
                    return
                # These fixed replies bypass the usual model latency. Give
                # another fragment of the same caller turn time to interrupt
                # this processor before opening an Azure audio context.
                await asyncio.sleep(0.65)
                if self.state.ending:
                    return
                words, done = reply
                if done and self.can_end:
                    self.state.ending = True
                    self.state.record.mark_stage("ended_by_agent")
                await self.push_frame(TTSSpeakFrame(words))
                if done and self.can_end:
                    await self.push_frame(EndWorkerFrame(reason="wrong recipient"))
                return
            if unfinished_detail(messages):
                # Smart Turn sometimes finalizes "my new address is" as a
                # complete sentence. New speech interrupts this wait, keeping
                # the fragment in context for the next turn. If the caller
                # genuinely stops, let the model ask for the missing value.
                await asyncio.sleep(1.6)
        await self.push_frame(frame, direction)
