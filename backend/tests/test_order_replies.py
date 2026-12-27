from unittest.mock import AsyncMock

import pytest
from pipecat.frames.frames import LLMContextFrame, TTSSpeakFrame
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.frame_processor import FrameDirection

from app.agent.order_privacy import OrderTurnGuard
from app.agent.order_replies import confirms_name, local_receipts, receipt, routine_reply, stock_order
from app.agent.state import CallState
from app.agents.prompting import render_first_message
from app.agents.templates import demo_agent_config


def user(text):
    return {"role": "user", "content": text}


def assistant(text):
    return {"role": "assistant", "content": text}


@pytest.mark.parametrize("change", [
    {"system_prompt": "Follow a different sales script."},
    {"first_message": "Would you like a callback?"},
    {"first_message_mode": "user_first"},
    {"knowledge": "Never read the items aloud."},
    {"voice_style_rules": False},
    {"stay_on_task": False},
])
def test_custom_flows_keep_their_own_replies(change):
    config = demo_agent_config()
    assert stock_order(config)
    assert not stock_order(config.model_copy(update=change))


def test_receipts_only_for_default_local_tool():
    config = demo_agent_config()
    assert local_receipts(config)
    config.tools[0].url = "https://example.org/orders"
    assert not local_receipts(config)
    config = demo_agent_config()
    config.call.tool_filler = "Please wait."
    assert not local_receipts(config)


@pytest.mark.parametrize("answer", [
    "हां, मेरा भाई बोल रहा है", "हाँ, order cancel कर दो", "हां?", "Yes, who is this?", "नहीं", "हाँ, रुकिए",
])
def test_ambiguous_or_compound_answer_does_not_trigger_readout(answer):
    config = demo_agent_config()
    greeting = render_first_message(config)
    assert routine_reply([assistant(greeting), user(answer)], greeting, config.variables, "") is None


async def test_uninterrupted_greeting_and_clear_confirmation_only_read_the_order():
    config = demo_agent_config()
    greeting = render_first_message(config)
    state = CallState("order", variables=config.variables)
    guard = OrderTurnGuard("Rahul", state, True, greeting=greeting)
    guard.push_frame = AsyncMock()
    messages = [assistant(greeting), user("हां जी,"), user("बोलिए.")]
    frame = LLMContextFrame(context=LLMContext(messages=messages))
    await guard.process_frame(frame, FrameDirection.DOWNSTREAM)
    out = guard.push_frame.await_args.args[0]
    assert isinstance(out, TTSSpeakFrame) and out.append_to_context
    assert all(state.variables[k] in out.text for k in ("items", "amount", "delivery_date"))
    assert all(state.variables[k] not in out.text for k in ("address", "order_id"))
    assert not state.order.last_action and not state.ending
    assert routine_reply([assistant(greeting[:15]), *messages[1:]], greeting, state.variables, "") is None
    assert routine_reply(messages, greeting, dict(state.variables, items="<speak>"), "") is None
    assert routine_reply(messages, greeting, dict(state.variables, amount=""), "") is None


def test_only_a_finished_order_gets_a_short_goodbye():
    messages = [assistant("आपका order confirm हो गया है।"), user("Thanks!")]
    assert routine_reply(messages, "Hi", {}, "confirm") == "धन्यवाद, अलविदा।"
    assert routine_reply(messages, "Hi", {}, "") is None
    assert routine_reply(messages, "Hi", {}, "update_address") is None
    assert routine_reply([*messages, user("Wait! Thanks.")], "Hi", {}, "confirm") is None
    assert routine_reply([assistant("Done."), user("Thank you")], "Hi", {}, "cancel") == "Thank you. Goodbye!"


def test_receipt_falls_back_for_questions_and_corrections():
    assert receipt([user("हां, confirm कर दो.")], "confirm")
    assert receipt([user("रुको रुको, मैंने कोई order नहीं किया है.")], "cancel")
    assert not receipt([user("हां, confirm कर दो?")], "confirm")
    assert not receipt([user("confirm मत करो")], "confirm")
    assert not receipt([user("हाँ, confirm कर दो और address बदल दो")], "confirm")


def test_receipt_acknowledgment_is_not_a_hangup_or_another_order_decision():
    from app.agent.tools import mutual_goodbye

    messages = [assistant("आपका order confirm हो गया है। धन्यवाद!"), user("ठीक है,")]
    words = routine_reply(messages, "Hi", {}, "confirm")
    assert words and not mutual_goodbye(words, "ठीक है,")
    assert not routine_reply(messages, "Hi", {}, "")
    assert not routine_reply([assistant("धन्यवाद, और कुछ?"), messages[-1]], "Hi", {}, "confirm")
    assert not routine_reply([messages[0], user("ठीक है, लेकिन रुको")], "Hi", {}, "confirm")


async def test_hangup_tool_is_only_available_after_caller_signs_off():
    from app.agent.tools import build_tools, order_tool_selector

    tools, _ = build_tools(demo_agent_config())
    guard = OrderTurnGuard("Rahul", CallState("order"), True, select_tools=order_tool_selector(tools))
    guard.push_frame = AsyncMock()
    context = LLMContext(tools=tools)
    for phrase, expected in [
        ("हां, confirm कर दो.", ["update_order"]),
        ("Thank you, that's all.", ["update_order", "end_call"]),
        ("Wait, don't cancel.", ["update_order"]),
        ("धन्यवाद. नमस्ते.", ["update_order", "end_call"]),
    ]:
        context.add_message(assistant("Anything else?"))
        context.add_message(user(phrase))
        await guard.process_frame(LLMContextFrame(context=context), FrameDirection.DOWNSTREAM)
        assert [t.name for t in context.tools.standard_tools] == expected
    assert len(tools.standard_tools) == 2


@pytest.mark.parametrize("question,expected", [
    ("नहीं,", "या delivery बदलनी है?"),
    ("Cancel कर दो.", "क्यों cancel"),
    ("Address बदल गया है.", "landmark"),
    ("क्या? फिर से बोलिए आवाज़ साफ़ नहीं आई.", "1299"),
])
def test_follow_up_requires_full_readout_and_never_commits_a_change(question, expected):
    config = demo_agent_config()
    greeting = render_first_message(config)
    intro = [assistant(greeting), user("हाँ जी, बोलिए")]
    readout = routine_reply(intro, greeting, config.variables, "")
    messages = [*intro, assistant(readout), user(question)]
    reply = routine_reply(messages, greeting, config.variables, "")
    assert expected in reply and reply.endswith("?")
    assert config.variables["address"] not in reply
    messages[-2] = assistant(readout[:20])
    assert not routine_reply(messages, greeting, config.variables, "")


@pytest.mark.parametrize("decision", [
    "हाँ, order confirm कर दो.", "cancel मत करो", "नहीं लेकिन Saturday को भेज दो",
    "Address बदल गया है, पहले कीमत बताओ", "मैंने कोई order नहीं किया है",
    "फिर से बोलिए लेकिन order cancel करना है",
])
def test_decisions_and_compound_requests_still_go_to_the_model(decision):
    config = demo_agent_config()
    greeting = render_first_message(config)
    intro = [assistant(greeting), user("हाँ")]
    readout = routine_reply(intro, greeting, config.variables, "")
    assert not routine_reply([*intro, assistant(readout), user(decision)], greeting, config.variables, "")


def test_only_complete_signoffs_and_payment_questions_get_stock_answers():
    messages = [assistant("आपका order confirm हो गया है।"), user("धन्यवाद"), user("अलविदा।")]
    assert "अलविदा" in routine_reply(messages, "Hi", {}, "confirm")
    assert not routine_reply([messages[0], user("रुको"), *messages[1:]], "Hi", {}, "confirm")
    payment = [messages[0], user("शुक्रिया, payment कैसे करूंगा?")]
    assert "cash या UPI" in routine_reply(payment, "Hi", {}, "reschedule")
    assert not routine_reply(payment, "Hi", {}, "cancel")
    assert not routine_reply([*payment, user("PIN चाहिए?")], "Hi", {}, "confirm")


def test_split_repeat_only_after_a_complete_readout():
    config = demo_agent_config()
    greeting = render_first_message(config)
    intro = [assistant(greeting), user("हाँ")]
    readout = routine_reply(intro, greeting, config.variables, "")
    messages = [*intro, assistant(readout), user("क्या"), user("फिर से बोलिए")]
    assert routine_reply(messages, greeting, config.variables, "") == readout
    assert routine_reply([user("Hello?")], greeting, config.variables, "") == greeting
    assert not routine_reply([user("Hello? Who is this?")], greeting, config.variables, "")


@pytest.mark.parametrize("date,phrase,allowed", [
    ("2026-12-19", "Thursday को कोई घर पर नहीं है. Saturday को भेज दो.", True),
    ("2026-12-19", "Thursday को मैं घर पर नहीं हूं. हूं. Saturday को भेज दो.", True),
    ("2026-12-19", "Saturday को भेज दो.", True),
    ("2026-12-19", "Friday को भेज दो.", False),
    ("2026-12-19", "Saturday को भेज दो?", False),
    ("2026-12-19", "Saturday को भेज दो, या फिर Sunday.", False),
    ("2026-12-19", "Saturday को मत भेजना.", False),
    ("bad date", "Saturday को भेज दो.", False),
])
def test_reschedule_receipt_requires_an_explicit_matching_day(date, phrase, allowed):
    words = receipt([user(phrase)], "reschedule", date)
    assert bool(words) is allowed
    if words:
        assert "Saturday" in words and "19 December" in words


def test_post_cancellation_dispute_only_acknowledges_completed_action():
    messages = [assistant("आपका order cancel कर दिया गया है।"), user("लेकिन मैंने कोई order ही नहीं किया था.")]
    assert "cancel" in routine_reply(messages, "Hi", {}, "cancel")
    assert not routine_reply(messages, "Hi", {}, "confirm")
    assert not routine_reply(messages, "Hi", {}, "")
    assert not routine_reply([*messages, user("पैसे वापस कब मिलेंगे?")], "Hi", {}, "cancel")


@pytest.mark.parametrize("closing", [
    "ठीक है, अलविदा।", "धन्यवाद, आपका भी दिन शुभ हो.", "शुक्रिया, फिर मिलते हैं।",
    "आपका भी धन्यवाद. अलविदा.", "बहुत-बहुत धन्यवाद", "धन्यवाद, अच्छा दिन रहे.",
])
def test_courtesies_cannot_hide_a_request(closing):
    prior = assistant("आपका order confirm हो गया है।")
    assert routine_reply([prior, user(closing)], "Hi", {}, "confirm") == "धन्यवाद, अलविदा।"
    assert not routine_reply([prior, user(closing), user("पर एक बात और")], "Hi", {}, "confirm")
    assert not routine_reply([prior, user("रुकिए"), user(closing)], "Hi", {}, "confirm")


def test_tool_receipt_preserves_split_questions_and_corrections():
    assert not receipt([user("मुझे payment भी बताइए"), user("order confirm कर दो")], "confirm")
    assert not receipt([user("cancel मत करो"), user("हां")], "confirm")
    assert receipt([user("जी हां"), user("order confirm कर दीजिए"), user("धन्यवाद")], "confirm")


@pytest.mark.parametrize("request_text", [
    "हां, ठीक है. Order confirm कर दो please.", "बिल्कुल, order confirm कर दीजिए.",
    "जी हां, मेरा order confirm कर दो.", "नहीं नहीं रुको, cancel मत करो, confirm कर दो",
])
def test_explicit_confirmation_only_gets_its_matching_receipt(request_text):
    assert receipt([user(request_text)], "confirm")
    assert not receipt([user(request_text)], "cancel")
    assert not receipt([user(request_text), user("लेकिन address बदल गया है")], "confirm")
    assert not routine_reply([assistant("Hello"), user(request_text)], "Hello", {}, "")


def test_thanks_cannot_swallow_a_stop_command():
    assert not routine_reply([assistant("Done."), user("धन्यवाद, रुकिए जी")], "Hello", {}, "confirm")


def test_delivery_acknowledgments_require_the_right_item_or_current_day():
    variables = dict(items="running shoes", delivery_date="Thursday")
    prior = assistant("आपका order confirm हो गया है।")
    waiting = [prior, user("धन्यवाद, मैं Thursday का इंतज़ार करूंगा.")]
    assert routine_reply(waiting, "Hi", variables, "confirm")
    assert not routine_reply(waiting, "Hi", variables, "reschedule", "2026-12-19")
    assert not routine_reply(waiting, "Hi", variables, "reschedule", "")
    assert routine_reply(waiting, "Hi", variables, "reschedule", "2026-12-17")
    assert not routine_reply(waiting, "Hi", variables, "cancel")
    items = [prior, user("धन्यवाद, मुझे shoes चाहिए थे.")]
    assert routine_reply(items, "Hi", variables, "confirm")
    assert not routine_reply(items, "Hi", dict(items="boots"), "confirm")
    assert not routine_reply([*items, user("लेकिन size क्या है?")], "Hi", variables, "confirm")


def test_thanks_by_name_preserves_language_and_questions():
    prior = assistant("आपका order confirm हो गया है।")
    variables = {"agent_name": "Riya"}
    start = [prior, user("Thank you, रिया.")]
    assert "Have a nice day" in routine_reply([*start, user("Have a nice day!")], "Hi", variables, "confirm")
    assert "अलविदा" in routine_reply([*start, user("फिर मिलते हैं")], "Hi", variables, "confirm")
    assert not routine_reply([*start, user("refund कब आएगा?")], "Hi", variables, "confirm")
    assert not routine_reply(start, "Hi", {"agent_name": "Geeta"}, "confirm")


def test_hello_can_repeat_during_a_cut_off_greeting_without_disclosing_order_details():
    history = [assistant("नमस्ते"), user("Hello?"), assistant("नमस्ते"), user("hello")]
    greeting = "नमस्ते, क्या मेरी बात Rahul से हो रही है?"
    assert routine_reply(history, greeting, {}, "") == greeting
    assert not routine_reply([assistant("Can you hear me?"), *history], greeting, {}, "")
    assert not routine_reply([user("Hello? wrong number."), *history], greeting, {}, "")


def test_anticipation_and_personal_thanks_may_continue():
    from app.agent.order_replies import unfinished_thanks

    assert unfinished_thanks("शुक्रिया, मीना जी")
    assert unfinished_thanks("Thank you, मैं इंतज़ार करूंगा delivery का.")
    assert not unfinished_thanks("Thank you, मैं इंतज़ार करूंगा delivery का. Bye.")
    assert not unfinished_thanks("Thank you, have a great day!")
    assert not unfinished_thanks("शुक्रिया, payment कैसे करूं?")


@pytest.mark.parametrize("parts", [
    ["हां, order confirm कर दीजिए.", "धन्यवाद."],
    ["Please cancel the order, thanks."],
    ["Saturday को भेज दो", "शुक्रिया."],
])
async def test_thanks_cannot_offer_a_hangup_alongside_a_pending_order_change(parts):
    from app.agent.tools import build_tools, order_tool_selector

    tools, _ = build_tools(demo_agent_config())
    guard = OrderTurnGuard("Rahul", CallState("order"), True, select_tools=order_tool_selector(tools))
    guard.push_frame = AsyncMock()
    context = LLMContext(messages=[assistant("Confirm?"), *map(user, parts)], tools=tools)
    await guard.process_frame(LLMContextFrame(context=context), FrameDirection.DOWNSTREAM)
    assert [t.name for t in context.tools.standard_tools] == ["update_order"]
    context.add_message(assistant("Done."))
    context.add_message(user("Thanks, goodbye."))
    await guard.process_frame(LLMContextFrame(context=context), FrameDirection.DOWNSTREAM)
    assert [t.name for t in context.tools.standard_tools] == ["update_order", "end_call"]


@pytest.mark.parametrize("action,phrase", [
    ("cancel", "बस order cancel कर दीजिए."),
    ("confirm", "ठीक है, मैं order confirm करता हूं. धन्यवाद."),
])
def test_completed_action_gets_only_its_own_receipt(action, phrase):
    assert receipt([user(phrase)], action)
    assert not receipt([user(phrase), user("रुको")], action)
    assert not receipt([user(phrase)], "confirm" if action == "cancel" else "cancel")


@pytest.mark.parametrize("action,parts", [
    ("confirm", ["हां हां,", "confirm कर दो."]),
    ("cancel", ["कारण ज़रूरी नहीं है", "बस cancel कर दें."]),
])
def test_simple_split_decision_keeps_receipt_free_of_unverified_promises(action, parts):
    messages = [user(part) for part in parts]
    words = receipt(messages, action)
    assert words and action in words and "कल" not in words
    assert not receipt([*messages, user("पैसे कब मिलेंगे?")], action)
    assert not receipt([user("मत करो"), *messages], action)


@pytest.mark.parametrize("answer", ["हां जी, बोलिए.", "Wrong number!"])
async def test_order_guard_withdraws_speculation_before_speaking(answer):
    from pipecat.frames.frames import EagerEndOfTurnCancelFrame

    config = demo_agent_config()
    greeting = render_first_message(config)
    state = CallState("order", variables=config.variables)
    guard = OrderTurnGuard("Rahul", state, True, greeting=greeting)
    guard.push_frame = AsyncMock()
    guard.broadcast_frame = AsyncMock()
    messages = [assistant(greeting), user(answer)]
    assert guard.veto_speculation(messages)
    frame = LLMContextFrame(context=LLMContext(messages=messages), speculation=True)
    await guard.process_frame(frame, FrameDirection.DOWNSTREAM)
    guard.broadcast_frame.assert_awaited_once_with(EagerEndOfTurnCancelFrame)
    guard.push_frame.assert_not_awaited()
    assert not state.order.last_action and not state.ending


@pytest.mark.parametrize("request_text,day", [
    ("Thik hai, lekin main abhi shehar se bahar hoon, Saturday ko bhej do delivery.", "Saturday"),
    ("Thursday को मैं घर पर नहीं हूं. Saturday को भेज दो.", "Saturday"),
    ("Saturday को भेज दो या फिर Sunday", None),
    ("Saturday ko bhej do?", None),
    ("Saturday ko mat bhejna.", None),
])
def test_weekday_guard_uses_explicit_delivery_directive(request_text, day):
    from app.agent.order_replies import requested_weekday

    assert requested_weekday([user(request_text)]) == day


@pytest.mark.parametrize("name,answer,allowed", [
    ("Rahul", "हां, राहुल बोल रहा हूं.", True),
    ("Meena", "जी हाँ, मैं Meena बोल रही हूँ.", True),
    ("Priya", "हां, राहुल बोल रहा हूं.", False),
    ("Rahul", "राहुल बोल रहा हूं.", False),
    ("Rahul", "हां, राहुल का भाई बोल रहा हूं.", False),
    ("Rahul", "हां, राहुल बोल रहा हूं. अभी व्यस्त हूं.", False),
])
def test_named_affirmative_requires_matching_customer_and_complete_greeting(name, answer, allowed):
    config = demo_agent_config()
    variables = dict(config.variables, customer_name=name)
    greeting = render_first_message(config, variables)
    assert bool(routine_reply([assistant(greeting), user(answer)], greeting, variables, "")) is allowed
    assert not routine_reply([assistant(greeting[:-2]), user(answer)], greeting, variables, "")


def test_arrival_question_does_not_authorize_a_reschedule():
    from app.agent.order_replies import asks_about_arrival

    assert asks_about_arrival([user("haan bhai confirm kar do, kal aa jayega na?")])
    assert asks_about_arrival([user("कल आएगा ना?"), {"role": "assistant", "tool_calls": [{}]}])
    assert not asks_about_arrival([user("कल आएगा ना? नहीं, Saturday को भेज दो.")])
    assert not asks_about_arrival([user("kal delivery kar do")])


@pytest.mark.parametrize("text, name", [
    ("हां, राहुल बोल रहा हूं.", "Rahul"), ("जी हां, मैं Rahul बोल रहा हूं.", "Rahul"), ("हां जी, मैं प्रिया बोल रही हूं, बताइए.", "Priya Sharma"),
    ("हां, विक्रम बोल रहा हूं", "Vikram"), ("हां, शिखा बोल रही हूँ", "Shikha"), ("हां, ज़ोया बोल रही हूं", "Zoya"),
])
def test_the_customer_confirming_by_name_is_recognized_in_either_script(text, name):
    assert confirms_name(text, name)


@pytest.mark.parametrize("text, name", [
    ("हां, सुरेश बोल रहा हूं.", "Rahul"), ("राहुल का भाई बोल रहा हूं", "Rahul"), ("हां, राहुल बोल रहा हूं, order cancel कर दो", "Rahul"),
    ("राहुल बोल रहा हूं", "Rahul"), ("हां, रोहित बोल रहा हूं", "Rahul"), ("हां, राहुल बोल रहा हूं", ""), ("हां, भाई बोल रहा हूं", "Rahul"),
    ("हां, माया बोल रही हूं", "Mayank"), ("हां, राहुल नहीं बोल रहा हूं", "Rahul"),
])
def test_any_other_name_or_request_goes_to_the_model(text, name):
    assert not confirms_name(text, name)


def test_only_the_named_customer_hears_the_order_at_once():
    config = demo_agent_config()
    greeting = render_first_message(config)
    reply = lambda text: routine_reply([assistant(greeting), user(text)], greeting, config.variables, "")
    assert config.variables["items"] in reply("हां, राहुल बोल रहा हूं.")
    assert reply("हां, सुरेश बोल रहा हूं.") is None
