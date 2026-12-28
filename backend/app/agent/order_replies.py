"""Non-transactional replies and turn boundaries for the stock order confirmation flow."""
from __future__ import annotations

import re
from datetime import date, timedelta

from app.agents.schema import AgentConfig
from app.agents.templates import cod_confirmation
from app.agents.templates.tools import demo_tool_url

# Match the whole utterance. A question, correction or extra instruction needs
# the model, even if it starts with a greeting or ends with "thanks".
_INTRO = re.compile(r"(?:जी )?(?:हां|हाँ|haan)(?: जी)?(?: (?:बोलिए|बोलिये|boliye))?", re.I)
_THANKS = r"(?:बहुत[ -]){0,2}(?:धन्यवाद|शुक्रिया|thank you|thanks)"
_GOODBYE = r"(?:अलविदा|नमस्ते|बाय|फिर मिलते हैं|फिर मिलेंगे|फिर बात (?:करेंगे|होगी|होती है)|bye|goodbye|you too|take care)"
_DAY_WISH = r"(?:दिन (?:शुभ|अच्छा)|(?:शुभ|अच्छा) दिन)(?: हो| रहे)?(?: आपका)?"
_ENGLISH_WISH = r"have a (?:nice|lovely|good|great) day(?: too)?"
_WISH = rf"{_ENGLISH_WISH}|(?:(?:आपका|आपको)(?: भी)? )?{_DAY_WISH}|(?:आपका|आपको) भी"
# Limit a closing to a few complete courtesies. A question, correction
# or request anywhere in the turn must still reach the model.
_COURTESY = rf"(?:{_THANKS}(?: जी)?|{_GOODBYE}|{_WISH}|आपका {_THANKS})"
_SIGNOFF = re.compile(
    rf"(?:(?:जी |ठीक है |नहीं बस इतना ही )?{_COURTESY}(?: (?:{_COURTESY}|ठीक है)){{0,2}}|"
    rf"{_THANKS} (?:(?:फिर से )?call करने के लिए|for calling)|"
    rf"{_THANKS} फिर call कर(?:ता हूं|ती हूं|ूंगा|ूंगी)(?: अगर कुछ और चाहिए होगा)?|"
    r"(?:नहीं )?कुछ और मदद नहीं चाहिए)", re.I,
)
_SALUTATION = r"(?:hello|hi|हेलो|हैलो|नमस्ते)\??"
_HELLO = re.compile(rf"{_SALUTATION}(?: (?:हां |हाँ )?{_SALUTATION})?", re.I)
_PAYMENT = re.compile(
    rf"(?:{_THANKS} )?(?:payment|पैसे) कैसे (?:करूँ|करूं|करना है|करूंगा|करूंगी|दूँ|दूं)\??", re.I,
)
_DISPUTE = re.compile(
    rf"(?:(?:{_THANKS}|ठीक है) )?(?:(?:पर|लेकिन|फिर भी) )?"
    r"(?:कृपया ध्यान रखें कि )?"
    r"(?:मैंने (?:(?:कोई )?order|कुछ order) "
    r"(?:(?:ही )?नहीं (?:किया|दिया)|(?:किया|दिया) ही नहीं)(?: है| था)?|मेरा (?:कोई )?order (?:ही )?नहीं था)", re.I,
)
_DAY = r"(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)"
_DELIVERY = re.compile(
    rf"(?:{_DAY} को (?:मैं घर पर नहीं हूं(?: हूं)?|कोई घर पर नहीं है(?: है)?) )?"
    rf"(?P<day>{_DAY}) को (?:भेज दो|भेज दीजिए|delivery कर दो|delivery कर दीजिए)", re.I,
)
# The transcriber can render the instruction in either script. Only use a
# terminal directive to reject a conflicting weekday, never to approve a write.
_DELIVERY_DIRECTIVE = re.compile(
    rf"(?:^| )(?P<day>{_DAY}) (?:को|ko) (?:bhej (?:do|dijiye)|भेज दो|भेज दीजिए|"
    r"delivery (?:kar do|kar dijiye|कर दो|कर दीजिए))(?: delivery)?(?: please)?$", re.I,
)
_REPEAT = re.compile(
    r"(?:क्या\?? )?(?:फिर से|दोबारा|एक बार और) (?:बोलिए|बताइए|बोलिये)"
    r"(?: आवाज़? (?:साफ़? )?नहीं आई)?", re.I,
)
_ADDRESS_CHANGE = re.compile(r"(?:मेरा )?(?:address|पता) (?:बदल गया है|बदलना है|change करना है)", re.I)
_CANCEL = re.compile(
    rf"(?:(?:बस|please|कृपया) )?(?:मेरा )?(?:order )?cancel कर (?:दो|दीजिए|दें)(?: {_THANKS})?", re.I,
)
_CANCEL_REQUEST = re.compile(
    r"(?:मुझे (?:order )?cancel करना है|मैं (?:order )?cancel करना चाह(?:ता|ती) (?:हूं|हूँ)|"
    r"(?:कारण|वजह) (?:बताना )?ज़?रूरी नहीं है (?:बस )?(?:order )?cancel कर (?:दो|दीजिए|दें))", re.I,
)
# An explicit reversal still goes to the model. Only acknowledge it when
# the tool has actually returned a confirmed order.
_REVERSE_CANCEL = re.compile(
    r"(?:(?:नहीं|नही|रुको|रुकिए) ){0,4}(?:order )?cancel मत करो (?:order )?confirm कर (?:दो|दीजिए|दें)", re.I,
)
_CONFIRM = re.compile(
    r"(?:(?:हाँ|हां|जी) ){0,2}(?:(?:बिलकुल|बिल्कुल|ठीक है) )?"
    r"(?:(?:(?:please|कृपया) )?(?:मेरा )?(?:order )?confirm कर (?:दो|दीजिए|दें)|"
    r"मैं (?:अपना )?order confirm कर(?:ता|ती) (?:हूं|हूँ))"
    rf"(?: please)?(?: {_THANKS})?", re.I,
)


_SELF_INTRO = re.compile(
    r"(?:जी )?(?:हां|हाँ|haan)(?: जी)?(?: मैं)? (?P<name>[a-zA-Z\u0900-\u097f]{2,30})(?: ही)? बोल (?:रहा|रही) (?:हूं|हूँ)"
    r"(?: (?:बोलिए|बोलिये|बताइए|बताइये))?", re.I,
)
# Enough of each script to tell whether two spellings are the same name.
_DEVANAGARI = dict(zip("कखगघचछजझटठडढतथदधनणपफबभमयरलवशषसहंँङञ", "kkggccjjttddttddnnpfbbmyrlvssshnnnn", strict=True))


def _consonants(name: str) -> str:
    """"Rahul" and "राहुल" are both "rhl"."""
    out = name.casefold()
    for a, b in (("ksh", "ks"), ("sh", "s"), ("ch", "c"), ("kh", "k"), ("gh", "g"), ("th", "t"), ("dh", "d"), ("bh", "b"),
                 ("ph", "f"), ("jh", "j"), ("w", "v"), ("z", "j"), ("q", "k"), ("x", "ks")):
        out = out.replace(a, b)
    out = "".join(_DEVANAGARI.get(c, c) for c in out)
    return re.sub(r"(.)\1+", r"\1", re.sub(r"[^b-df-hj-np-tv-z]", "", out))


def confirms_name(text: str, customer: str) -> bool:
    """"हां, राहुल बोल रहा हूं" from Rahul. Any other name needs the model, which guards the order."""
    said = _SELF_INTRO.fullmatch(normalize(text))
    first = next(iter(str(customer or "").split()), "")
    want = _consonants(first)
    return bool(said and len(want) >= 2 and _consonants(said["name"]) == want)


def self_introduction(text: str) -> bool:
    return bool(_SELF_INTRO.fullmatch(normalize(text)))


def normalize(text: str) -> str:
    return re.sub(r"[\s,.!।]+", " ", text).strip()


def unfinished_thanks(text: str) -> bool:
    """A caller thanking someone by name or describing delivery may add a farewell."""
    text = normalize(text)
    if re.fullmatch(rf"(?:(?:ठीक है|okay|ok|नहीं) )?{_THANKS}", text, re.I):
        return True
    if not re.match(rf"^{_THANKS} ", text, re.I) or "?" in text:
        return False
    if _SIGNOFF.fullmatch(text) or _DISPUTE.fullmatch(text) or _PAYMENT.fullmatch(text):
        return False
    if re.search(rf" (?:{_GOODBYE}|{_WISH})$", text, re.I):
        return False
    # A courtesy can span languages and several clauses before a sign-off.
    # Its word count is a poor endpoint signal. Keep listening unless the
    # caller has moved on to an order request or a question.
    return not re.search(
        r"\b(?:cancel|confirm|reschedule|change|update|stop|wait a minute|why|how|when|where)\b"
        r"|रद्द|बदल|रुकिए|रुको|कब|क्यों|कैसे|कहां|कहाँ|क्या", text, re.I,
    )


def bare_goodbye(text: str) -> bool:
    """"अलविदा" on its own is often half of "अलविदा, धन्यवाद!"."""
    return bool(re.fullmatch(r"(?:(?:ठीक है|okay|ok|जी) )?(?:अलविदा|बाय|bye|goodbye)", normalize(text), re.I))


def explicit_order_request(text: str) -> bool:
    """A complete request can start held inference while ASR catches up."""
    words = normalize(text)
    return any(pattern.fullmatch(words) for pattern in (
        _DELIVERY, _CANCEL, _CANCEL_REQUEST, _CONFIRM, _REVERSE_CANCEL,
    ))


def complete_order_phrase(text: str) -> bool:
    """Only a self-contained utterance can disambiguate a hesitant acoustic endpoint."""
    words = normalize(text)
    return explicit_order_request(words) or any(pattern.fullmatch(words) for pattern in (
        _INTRO, _SELF_INTRO, _SIGNOFF, _HELLO, _PAYMENT, _DISPUTE, _REPEAT, _ADDRESS_CHANGE,
    )) or words in ("नहीं", "नही", "ठीक है")


def follows_readout(previous: dict, readout: str) -> bool:
    """The entire readout must have played before answering a follow-up."""
    return (previous.get("role") == "assistant" and not previous.get("tool_calls")
            and previous.get("content") == readout)


def stock_order(config: AgentConfig) -> bool:
    """Never replace custom instructions or a custom identity check."""
    return (config.system_prompt == cod_confirmation.PROMPT and config.stay_on_task
            and config.first_message_mode == "assistant_first"
            and config.first_message == cod_confirmation.FIRST_MESSAGE
            and config.knowledge == cod_confirmation.KNOWLEDGE
            and config.voice_style_rules and config.call.max_reply_words in (0, 35))


def local_receipts(config: AgentConfig) -> bool:
    """Only the built-in endpoint has a known response contract."""
    tools = [tool for tool in config.tools if tool.enabled]
    return (stock_order(config) and len(tools) == 1 and tools[0].name == "update_order"
            and tools[0].url == demo_tool_url("update_order") and not tools[0].speak_on_start
            and config.call.tool_filler == "जी, एक second।")


def caller_turn(messages: list) -> tuple[dict, str]:
    """The prior assistant or tool message and all consecutive caller fragments."""
    if not messages:
        return {}, ""
    # The recognizer can split a phrase across adjacent caller messages.
    # Match the whole group so a trailing "thanks" cannot hide a correction.
    start = len(messages) - 1
    while start and messages[start - 1].get("role") == "user":
        start -= 1
    text = normalize(" ".join(str(m.get("content")) for m in messages[start:]))
    previous = messages[start - 1] if start else {}
    return previous, text


CONFIRMED = "आपका order confirm हो गया है। धन्यवाद!"
CANCELLED = "आपका order cancel कर दिया गया है। धन्यवाद!"


def next_weekday(day: str, today: date) -> date:
    for offset in range(1, 8):
        candidate = today + timedelta(days=offset)
        if candidate.strftime("%A").casefold() == day.casefold():
            return candidate
    raise ValueError("Unknown weekday")


def last_request(messages: list) -> str:
    """The caller's whole request, before any trailing tool messages."""
    end = next((i + 1 for i in range(len(messages) - 1, -1, -1) if messages[i].get("role") == "user"), 0)
    _, text = caller_turn(messages[:end])
    return text


def explicitly_reconfirms(messages: list) -> bool:
    text = last_request(messages)
    return bool(_CONFIRM.fullmatch(text) or _REVERSE_CANCEL.fullmatch(text) or re.fullmatch(
        r"(?:yes |actually )?(?:please )?(?:confirm|reinstate) (?:my |the )?order(?: please)?", text, re.I,
    ))


def asks_about_arrival(messages: list) -> bool:
    """Asking if delivery is tomorrow is not a request to move it."""
    return bool(re.search(
        r"(?:^| )(?:kal|कल|tomorrow) (?:delivery )?"
        r"(?:aa ja(?:ye|e)ga|aayega|आ जाएगा|आएगा|hogi|होगी|right)(?: na| ना| न)?[?]*$",
        last_request(messages), re.I,
    ))


_CONFIRM_DIRECTIVE = re.compile(r"(?:^| )confirm (?:कर|kar) ?(?:दो|दीजिए|दीजिये|दें|do|dijiye|dein)(?= |$)|^(?:please )?confirm (?:it|my order|the order)\b", re.I)
_WEEKDAYS = (
    r"monday|सोमवार|somvaar|somwar", r"tuesday|मंगलवार|mangalvaar|mangalwar", r"wednesday|बुधवार|budhvaar|budhwar",
    r"thursday|गुरुवार|गुरूवार|बृहस्पतिवार|guruvaar|guruwar", r"friday|शुक्रवार|shukravaar|shukrawar",
    r"saturday|शनिवार|shanivaar|shaniwar", r"sunday|रविवार|इतवार|ravivaar|raviwar|itvaar",
)
# A caller can point at a date without naming it. Leave those to the model.
_RELATIVE_DAY = re.compile(
    r"(?:^| )(?:कल|परसों|kal|parson|tomorrow|next|अगले|अगला|agle|weekend|week|हफ़?्ते|दिन बाद|din baad|days? (?:later|after)|"
    r"later|बाद में|baad mein|reschedule|postpone|(?:date|delivery|दिन|day) (?:बदल|badal|change))", re.I,
)


def unasked_delivery_day(messages: list, delivery_date: object) -> bool:
    """The caller said "confirm", but the new date was never mentioned on the call.

    A misheard "Thursday" once arrived as "3rd day ... order confirm कर दो"
    and the model moved the order to a Monday nobody had asked for.
    """
    if not _CONFIRM_DIRECTIVE.search(last_request(messages)):
        return False
    try:
        day = date.fromisoformat(str(delivery_date))
    except ValueError:
        return False  # the order system rejects it with its own message
    said = {role: normalize(" ".join(
        m["content"] for m in messages if m.get("role") == role and isinstance(m.get("content"), str)
    )) for role in ("user", "assistant")}
    if _RELATIVE_DAY.search(said["user"]):
        return False
    # "3rd day" is a count, or a misheard Thursday. "3rd" alone is a date.
    named = rf"{_WEEKDAYS[day.weekday()]}|(?<!\d){day.day}(?!\d)(?:st|nd|rd|th)?(?! (?:day|दिन))\b"
    return not re.search(named, f"{said['user']} {said['assistant']}", re.I)


def requested_weekday(messages: list) -> str | None:
    request = _DELIVERY_DIRECTIVE.search(last_request(messages))
    return request["day"] if request else None


def receipt(messages: list, action: str, delivery_date: str | None = None) -> str | None:
    """A simple decision needs only its result. Leave follow-ups to the model."""
    text = last_request(messages).casefold()
    if action == "reschedule" and delivery_date and (request := _DELIVERY.fullmatch(text)):
        try:
            day = date.fromisoformat(delivery_date)
        except (TypeError, ValueError):
            return None
        if day.strftime("%A").casefold() == request["day"].casefold():
            return f"आपकी delivery {day:%A}, {day.day} {day:%B} के लिए confirm हो गई है। धन्यवाद!"
    if action == "confirm" and (_CONFIRM.fullmatch(text) or _REVERSE_CANCEL.fullmatch(text) or text in ("हां", "हाँ")):
        return CONFIRMED
    if action == "cancel" and (_CANCEL.fullmatch(text) or _CANCEL_REQUEST.fullmatch(text) or re.fullmatch(
        r"(?:(?:रुको|रुकिए) )*मैंने (?:कोई )?order नहीं किया(?: है)?", text
    )):
        return CANCELLED
    return None


def _delivery_thanks(text: str, variables: dict, action: str, delivery_date: str) -> bool:
    """Acknowledge anticipation only if it agrees with the actual order."""
    if action not in ("confirm", "reschedule"):
        return False
    if item := re.fullmatch(rf"{_THANKS} मुझे ([a-zA-Z]+) (?:चाहिए (?:थे|था|थी)|का इंतज़?ार रहेगा)", text, re.I):
        return [item[1].casefold()] == str(variables.get("items", "")).casefold().split()[-1:]
    waiting = re.fullmatch(
        rf"{_THANKS} (?:मैं )?({_DAY}) का इंतज़?ार (?:करूंगा|करूंगी|रहेगा)(?: {_GOODBYE})?", text, re.I,
    )
    if not waiting:
        return False
    day = variables.get("delivery_date")
    if action == "reschedule":
        try:
            day = date.fromisoformat(delivery_date).strftime("%A")
        except (TypeError, ValueError):
            return False
    return waiting[1].casefold() == str(day).casefold()


THANKS = "धन्यवाद, शुभ दिन।"
GOODBYE = "धन्यवाद, अलविदा।"
WELCOME = "आपका स्वागत है, शुभ दिन।"
CLARIFY_NO = "क्या आप order cancel करना चाहते हैं या delivery बदलनी है?"
CANCEL_REASON = "क्या आप बता सकते हैं कि आप order क्यों cancel करना चाहते हैं?"
NEW_ADDRESS = "क्या आप पूरा नया address और पास का landmark बता सकते हैं?"
ROUTINE_LINES = (THANKS, GOODBYE, WELCOME, CLARIFY_NO, CANCEL_REASON, NEW_ADDRESS)


def routine_reply(messages: list, greeting: str, variables: dict, action: str, delivery_date: str = "") -> str | None:
    if not greeting or not messages or messages[-1].get("role") != "user":
        return None
    text = messages[-1].get("content")
    if not isinstance(text, str):
        return None
    previous, text = caller_turn(messages)
    if not action and _HELLO.fullmatch(text) and all(
        (m.get("role") == "user" and _HELLO.fullmatch(normalize(str(m.get("content"))))) or
        (m.get("role") == "assistant" and greeting.startswith(str(m.get("content"))))
        for m in messages[:-1]
    ):
        # An opening hello can interrupt the introduction. Repeat the identity
        # question without exposing any order details.
        return greeting if messages[0].get("content") != greeting else None
    if action in ("confirm", "cancel", "reschedule"):
        if previous.get("role") == "assistant" and previous.get("content") and not previous.get("tool_calls"):
            if action == "cancel" and (_DISPUTE.fullmatch(text) or re.fullmatch(
                    r"(?:ठीक है )?(?:धन्यवाद )?अब कोई समस्या नहीं है", text,
            )):
                return "जी, मैं समझ गई। आपका order cancel हो चुका है।"
            if action in ("confirm", "reschedule") and _PAYMENT.fullmatch(text):
                return "Delivery के समय आप cash या UPI से payment कर सकते हैं।"
            # Acknowledging a receipt isn't permission to hang up. Leave the
            # line open for the caller to sign off or change their mind.
            if text == "ठीक है" and "धन्यवाद" in str(previous["content"]) and "?" not in str(previous["content"]):
                return THANKS
            if _delivery_thanks(text, variables, action, delivery_date):
                return WELCOME
            # Strip a vocative only when it names this agent. Keep the
            # rest of the utterance, including any last-minute request.
            name = str(variables.get("agent_name") or "")
            if name and re.fullmatch(r"[a-zA-Z\u0900-\u097f]{1,30}", name):
                names = r"(?:riya|रिया)" if name.casefold() == "riya" else re.escape(name)
                text = re.sub(rf"^({_THANKS}) {names}(?: जी)?(?= |$)", r"\1", text, flags=re.I)
            if re.fullmatch(rf"(?:{_THANKS} )?{_ENGLISH_WISH}(?: (?:bye|goodbye))?", text, re.I):
                return "Thank you. Have a nice day!"
            if not _SIGNOFF.fullmatch(text):
                return None
            hindi = re.search(r"[\u0900-\u097f]", text + str(previous["content"]))
            return GOODBYE if hindi else "Thank you. Goodbye!"
        return None

    if action or messages[0].get("role") != "assistant" or messages[0].get("content") != greeting:
        return None
    readout = order_readout(variables)
    if readout and follows_readout(previous, readout):
        if _REPEAT.fullmatch(text):
            return readout
        if _ADDRESS_CHANGE.fullmatch(text):
            return NEW_ADDRESS
        if _CANCEL.fullmatch(text):
            return CANCEL_REASON
        if text in ("नहीं", "नही"):
            return CLARIFY_NO
        return None

    # Only a complete, uninterrupted greeting followed by a simple affirmative.
    if any(m.get("role") != "user" for m in messages[1:]):
        return None
    if _INTRO.fullmatch(text) or confirms_name(text, variables.get("customer_name", "")):
        return readout
    return None


def order_readout(variables: dict) -> str | None:
    item, day, amount = (variables.get(k, "") for k in ("items", "delivery_date", "amount"))
    if not all(isinstance(v, str) for v in (item, day, amount)):
        return None
    if not (re.fullmatch(r"[\w\u0900-\u097f -]{1,60}", item) and 1 <= len(item.split()) <= 8
            and re.fullmatch(r"Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday|tomorrow", day, re.I)
            and re.fullmatch(r"[1-9][0-9]{0,6}", amount)):
        return None
    when = "कल" if day.lower() == "tomorrow" else f"{day} को"
    return f"आपका {item} का order {when} आएगा। Delivery पर {amount} रुपये देने हैं। क्या मैं order confirm कर दूँ?"
