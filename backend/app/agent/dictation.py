"""Recognize pauses in order calls without rewriting caller text."""
import re

from app.quality.numbers import digits, to_digits

_INTRO = re.compile(
    r"(?:^|\s)(?:address|पता|पिन ?कोड|pin ?code|phone number|फ़ोन नंबर|फोन नंबर) "
    r"(?:is|है|hai)[\s.,:।]*$", re.I
)
_ADDRESS = re.compile(r"(?:^|\s)(?:address|पता) (?:is|है|hai)(?=[\s.,:।]|$)", re.I)
_PIN = re.compile(r"(?:\bpin(?: ?code)?|पिन(?: ?कोड)?)(?=[\s.,:-]|$)\s*(?:is|है|hai)?", re.I)
_DENIAL = re.compile(
    r"(?:मैं [\u0900-\u097f]+ (?:नहीं|नही) (?:हूँ|हूं)|"
    r"\b(?:stop|wait)[\s,.!]+(?:i am|i['’]m) not [a-z'-]+)[.!।, ]*$", re.I
)
_NUMBER = re.compile(r"(?:मेरा (?:फोन |फ़ोन )?(?:number|नंबर) है|\bmy (?:phone )?number is)\s+", re.I)


def pin_length(text: str) -> int | None:
    """Count dictated digits after a PIN label. Keep leading zeros and repeats."""
    if not (match := _PIN.search(text)):
        return None
    return _digit_count(text[match.end():])


def _digit_count(value: str) -> int | None:
    words = re.findall(r"[^\s.,:।!?-]+", value.casefold())
    values = to_digits([digits(w) for w in words])
    if not all(v.isdecimal() for v in values):
        return None
    return sum(map(len, values))


def dictated_number(text: str) -> bool:
    """A spoken number or a caller dictating their phone number, including corrections."""
    if _digit_count(text):
        return True
    if prefix := _NUMBER.search(text):
        first = re.split(r"[\s.,:।!?-]+", text[prefix.end():].strip(), maxsplit=1)[0]
        return digits(first.casefold()).isdecimal()
    return False


def dictated_address(text: str) -> bool:
    return bool(_ADDRESS.search(text))


def readback_acknowledged(text: str) -> bool:
    """Allow the rest of 'yes that's right ... now confirm the order'."""
    # A bare yes acknowledges the readback. It may precede an explicit
    # order decision or correction after another breath.
    words = re.sub(r"[\s,.!।]+", " ", text).strip()
    if re.fullmatch(r"(?:जी )?(?:हाँ|हां|yes|haan)(?: जी)?|जी|बिलकुल|बिल्कुल|correct|exactly", words, re.I):
        return True
    return bool(re.search(
        r"(?:^| )(?:सही है|ठीक है|वही है|यही है|sahi hai|(?:that['’]s|that is) (?:right|correct|the one)|"
        r"बिलकुल सही|बिल्कुल सही)$", words, re.I
    ))


def complete_readback_confirmation(text: str) -> bool:
    """Both halves are present, including an explicit, finished instruction."""
    words = re.sub(r"[\s,.!।]+", " ", text).strip()
    return bool(re.fullmatch(
        r"(?:(?:जी )?(?:हाँ|हां) )?(?:(?:यह|ये|बिल्कुल|बिलकुल) )?(?:सही|वही|यही) है "
        r"(?:(?:अब|कृपया) )?(?:इस )?order (?:को )?confirm (?:कर (?:दो|दीजिए|दें)|करें)|"
        r"(?:yes )?that(?: is|['’]s) (?:right|correct) (?:please )?confirm (?:the|my) order",
        words, re.I,
    ))


def self_introduction(text: str) -> bool:
    return bool(re.fullmatch(
        r"(?:(?:जी )?(?:हाँ|हां|yes)[,. ]+)?(?:मैं )?[a-zA-Z\u0900-\u097f ]{1,45} "
        r"बोल (?:रहा|रही) (?:हूं|हूँ)[,.!। ]*|"
        r"(?:जी )?(?:हाँ|हां)[,. ]+मैं [a-zA-Z\u0900-\u097f]{1,40} (?:हूं|हूँ)[,.!। ]*", text.strip(), re.I,
    ))


def pause_for(text: str, *, segments: int = 1, quiet: float = 0, after_address: bool = False) -> float:
    """Additional seconds after Smart Turn would otherwise close this turn.

    Count silence already spent on recognition and endpoint detection for
    multi-part addresses and acknowledgments of the readback.
    """
    if _INTRO.search(text):
        return 1.6
    if after_address and readback_acknowledged(text):
        return max(0.0, 2.1 - quiet)
    # The recognizer may deliver "हाँ जी," and "बोलिए" as adjacent
    # finals. Don't start a direct readout between the two.
    if re.fullmatch(r"(?:जी )?(?:हाँ|हां)(?: जी)?,", text.strip()):
        return max(0.0, 0.8 - quiet)
    # A refusal may be the start of a correction or "no more help".
    if re.fullmatch(r"(?:नहीं|नही|no),", text.strip(), re.I):
        return max(0.0, 1.0 - quiet)
    # A repeat request often continues with what was unclear. Let the
    # caller finish before replaying the full readout.
    if re.fullmatch(r"(?:क्या[?., ]*)?(?:फिर से|दोबारा|एक बार और) (?:बोलिए|बताइए|बोलिये)[,.!। ]*", text.strip()):
        return max(0.0, 1.05 - quiet)
    # Callers can introduce themselves, take a breath and then ask
    # why we called. Never use this timing hint to verify their identity.
    if self_introduction(text):
        return max(0.0, 1.5 - quiet)
    # A caller reiterating a dispute may pause before adding a request
    # or signing off. A closing or correction already attached needs no hold.
    if re.search(r"फिर भी|ध्यान रखें|ध्यान रखिए|मैंने कहा था|(?:धन्यवाद|शुक्रिया)[.,। ]+लेकिन", text) and re.search(
        r"(?:नहीं|नही) (?:(?:किया|दिया|मंगाया) )?(?:था|थी|है)[,.!। ]*$", text
    ):
        return max(0.0, 1.5 - quiet)
    # An unavailable delivery day often precedes an alternative date.
    if re.search(r"(?:मैं घर पर नहीं हूं|कोई घर पर नहीं है)[,.!। ]*$", text.strip()):
        return max(0.0, 1.1 - quiet)
    length = pin_length(text)
    if length is not None:
        return 1.2 if length < 6 else 0.0
    # A caller may finish "I'm not Rahul" with "you have the wrong
    # number". Keep listening before asking for a callback time.
    if re.fullmatch(r"(?:रुकिए|रुकिये|रुको|stop|wait)[.,!। ]*", text.strip(), re.I):
        return max(0.0, 1.0 - quiet)
    if _DENIAL.search(text):
        return max(0.0, 1.85 - quiet)
    if number := _NUMBER.search(text):
        # Allow a second group of digits or "no, I said ..." before
        # treating a partial phone number as the complete request.
        value = re.sub(r"\s+(?:नहीं|no)[,.!। ]*$", "", text[number.end():], flags=re.I)
        count = _digit_count(value)
        if count is not None and 0 < count < 10:
            return max(0.0, 1.5 - quiet)
    # A flat number, locality and landmark often arrive as separate ASR finals.
    # Wait only during an explicit dictation, not "my address changed".
    if match := _ADDRESS.search(text):
        # Only an opening fragment merits the longer wait. ASR can append
        # a comma even to a complete multi-part address ending with the city.
        value = text[match.end():].strip(" :,")
        if len(value.split()) <= 3 and text.rstrip().endswith(","):
            return max(0.0, 2.6 - quiet)
        if segments > 1:
            return max(0.0, 1.55 - quiet)
        # A final period after a building or locality does not mean the
        # caller has finished. City and PIN often arrive in the next breath.
        if value and not value.endswith("?") and len(value.split()) <= 2:
            return max(0.0, 1.25 - quiet)
    return 0.0
