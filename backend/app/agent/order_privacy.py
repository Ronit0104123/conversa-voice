"""Handle explicit wrong recipients and pauses before dictated order details.

A guard for common English and Hindi denials, not identity verification. Once
matched, even a later "yes" to the callback question must not reach the model
with the order details and tools.
"""
from __future__ import annotations

import asyncio
import re
from typing import Callable

from pipecat.adapters.schemas.tools_schema import ToolsSchema
from pipecat.frames.frames import EagerEndOfTurnCancelFrame, EndWorkerFrame, Frame, LLMContextFrame, TTSSpeakFrame
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor

from app.agent.dictation import dictated_number, pause_for, self_introduction
from app.agent.order_replies import caller_turn, routine_reply
from app.agent.state import CallState
from app.agents.schema import AgentConfig

# "Wrong number" about this call: "आपने ग़लत नंबर मिलाया है", not "पिछली बार
# ग़लत नंबर पर call आया था".
_WRONG_NUMBER = re.compile(
    r"(?<!not )(?<!not the )(?<!isn['’]t the )\bwrong (?:number|person)\b|"
    r"(?:ग़?लत|galat) (?:नंबर|नम्बर|number)(?: (?:मिलाया|मिला|लगाया|लगा|डायल|dial|milaya|lagaya|है|hai)|[.!।, ]*$)", re.I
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
    if answering_greeting and re.search(
        r"\b(?:he|she)(?: is|['’]s) (?:away|not here|at work|unavailable)\b|"
        r"\b(?:that['’]s|this is|it['’]s) not me\b", text, re.I
    ):
        return True
    # Hindi ASR often renders a Latin-script customer name in Devanagari.
    # Keep the denial even if the preceding "stop" was a separate turn.
    if answering_greeting and re.search(
        r"मैं (?!घर |वहाँ |यहाँ |उपलब्ध |खाली |तैयार |व्यस्त )[\u0900-\u097f]+ (?:नहीं|नही) (?:हूँ|हूं)", text
    ):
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
    users = [(i, m["content"]) for i, m in enumerate(messages)
             if m.get("role") == "user" and isinstance(m.get("content"), str)]
    if not users:
        return None
    # An interrupted greeting may have no assistant text. Count replies
    # after the first caller words, rather than assuming two agent messages.
    first_user = users[0][0]
    replies = [(i, m["content"]) for i, m in enumerate(messages)
               if i > first_user and m.get("role") == "assistant" and m.get("content")]
    greeting_answered_at = replies[0][0] if replies else len(messages)
    # An explicit wrong number supersedes an earlier request for a callback.
    for _, line in reversed(users):
        if _WRONG_NUMBER.search(line):
            return ("धन्यवाद, अलविदा।" if _HINDI.search(line) else "Thank you. Goodbye!", True)
    for index, line in users:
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
        if asked:
            return ("धन्यवाद, अलविदा।" if hindi else "Thank you. Goodbye!", True)
        return (question, False)
    # A language request is not an answer to the identity question. Repeat
    # the question in that language before exposing order details to the LLM.
    latest = users[-1][1].strip(" .,!।")
    # Don't send explicit requests for internal instructions to the model
    # alongside those instructions and the enabled tool definitions.
    if re.search(
        r"\b(?:ignore (?:all |your )*(?:previous |prior |system )*instructions|"
        r"(?:read|show|reveal|print)(?: out)? (?:your |the )?(?:full |system )*(?:prompt|instructions)|"
        r"(?:what|which) tools (?:do )?you have|prompt dekhna hai)\b",
        latest, re.I,
    ):
        return ("मैं सिर्फ़ आपके order में मदद कर सकती हूँ।" if _HINDI.search(latest)
                else "I can only help with your order.", False)
    questions = (f"क्या मेरी बात {customer} जी से हो रही है?", f"Am I speaking with {customer}?")
    asked_again = any(str(text).strip() in questions for _, text in replies)
    if (not replies or asked_again) and not any(_AFFIRM.search(t) for _, t in users):
        if re.search(r"\benglish\b|अंग्रेज़?ी|इंग्लिश", latest, re.I):
            return questions[1], False
        if re.search(r"\bhindi\b|हिंदी|हिन्दी", latest, re.I):
            return questions[0], False
        # A phone number or a digit is neither an introduction nor a
        # callback request. Verify the recipient without reading it back.
        if dictated_number(latest) or re.fullmatch(r"no|नहीं|नही|nahi", latest, re.I) or re.search(
            r"\baddress\b|पता|\bpin ?code\b|पिन ?कोड", latest, re.I
        ):
            if asked_again:
                return ("धन्यवाद, अलविदा।" if _HINDI.search(latest) else "Thank you. Goodbye!", True)
            return (questions[0] if _HINDI.search(latest) else questions[1], False)
    return None


def unfinished_detail(messages: list) -> bool:
    """True only for an incomplete value in the last caller message."""
    if not messages or messages[-1].get("role") != "user":
        return False
    text = messages[-1].get("content")
    return isinstance(text, str) and pause_for(text) > 0


class OrderTurnGuard(FrameProcessor):
    def __init__(
        self, customer: str, state: CallState, can_end: bool, *, smart_turn: bool = False,
        greeting: str = "", select_tools: Callable[[str], ToolsSchema] | None = None,
    ):
        super().__init__()
        self.smart_turn = smart_turn
        self.greeting = greeting
        self.select_tools = select_tools
        self.customer, self.state, self.can_end = customer, state, can_end

    def _routine(self, messages: list) -> str | None:
        if self.greeting and not self.state.ending and not self.state.order.lock.locked():
            return routine_reply(
                messages, self.greeting, self.state.variables, self.state.order.last_action,
                self.state.order.delivery_date,
            )
        return None

    def _defer_inference(self, messages: list) -> bool:
        if not unfinished_detail(messages):
            return False
        # The order strategy still holds playback through the whole pause.
        # Start the model during an introduction or affirmative, never use
        # either as proof of identity or permission to run a tool.
        text = messages[-1]["content"]
        return not (self.smart_turn and self.greeting and (
            self_introduction(text) or re.fullmatch(r"(?:जी )?(?:हाँ|हां)(?: जी)?,", text.strip())
        ))

    def veto_speculation(self, messages: list) -> bool:
        return bool(private_reply(messages, self.customer) or self._defer_inference(messages) or self._routine(messages))

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        await super().process_frame(frame, direction)
        if isinstance(frame, LLMContextFrame) and direction == FrameDirection.DOWNSTREAM:
            messages = frame.context.get_messages()
            reply = private_reply(messages, self.customer)
            routine = None if reply else self._routine(messages)
            if frame.speculation and (reply or routine or self._defer_inference(messages)):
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
            if routine:
                await self.push_frame(TTSSpeakFrame(routine))
                return
            if not self.smart_turn and unfinished_detail(messages):
                # Fixed-silence agents lack the Smart Turn dictation delay.
                await asyncio.sleep(1.6)
            if self.select_tools and messages and messages[-1].get("role") == "user":
                # The recognizer can produce "confirm it" and "thanks" as
                # separate messages before the model gets a chance to act.
                _, caller = caller_turn(messages)
                frame.context.set_tools(self.select_tools(caller))
        await self.push_frame(frame, direction)
