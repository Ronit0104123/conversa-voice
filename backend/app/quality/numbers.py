"""
Spoken numbers to digits, for comparing transcripts.

Deepgram writes Hindi numbers as words (बारह, नौ आठ सात) while a reviewer
or the second listen may write digits (12, 987). Comparing them as-is would count
every number as misheard, so both sides go through here first.

Covered: Hindi 0–99 in Devanagari (each is its own word), Hindi 0–10 in
Latin letters, English digit words, and "double"/"triple" before a digit, as Indians read out phone
numbers ("double five" = 55). Hundreds and thousands stay as words.

दो/do and एक/ek are also "give" and "a" ("de do", "ek baar"), and "one"
is a pronoun, so those count as digits only next to another number.
"""
from __future__ import annotations

from typing import List, Sequence

# 1–99: in Hindi each number is its own word.
_HINDI = """
एक दो तीन चार पांच छह सात आठ नौ
दस ग्यारह बारह तेरह चौदह पंद्रह सोलह सत्रह अठारह उन्नीस
बीस इक्कीस बाईस तेईस चौबीस पच्चीस छब्बीस सत्ताईस अट्ठाईस उनतीस
तीस इकतीस बत्तीस तैंतीस चौंतीस पैंतीस छत्तीस सैंतीस अड़तीस उनतालीस
चालीस इकतालीस बयालीस तैंतालीस चौवालीस पैंतालीस छियालीस सैंतालीस अड़तालीस उनचास
पचास इक्यावन बावन तिरपन चौवन पचपन छप्पन सत्तावन अट्ठावन उनसठ
साठ इकसठ बासठ तिरसठ चौंसठ पैंसठ छियासठ सड़सठ अड़सठ उनहत्तर
सत्तर इकहत्तर बहत्तर तिहत्तर चौहत्तर पचहत्तर छिहत्तर सतहत्तर अठहत्तर उन्यासी
अस्सी इक्यासी बयासी तिरासी चौरासी पचासी छियासी सत्तासी अट्ठासी नवासी
नब्बे इक्यानवे बानवे तिरानवे चौरानवे पचानवे छियानवे सत्तानवे अट्ठानवे निन्यानवे
""".split()

# Other spellings, and zero.
_EXTRA = {"शून्य": 0, "सुन्न": 0, "जीरो": 0, "छः": 6, "छे": 6, "छै": 6, "पन्द्रह": 15}

_ENGLISH = "zero one two three four five six seven eight nine".split()
# Romanised Hindi, so "do" and "दो" (or "ek" and "एक") stay the same token.
_ROMAN = {"shunya": 0, "ek": 1, "do": 2, "teen": 3, "char": 4, "chaar": 4, "paanch": 5, "panch": 5,
          "chhe": 6, "chhah": 6, "saat": 7, "aath": 8, "nau": 9, "das": 10}
_REPEAT = {"double": 2, "डबल": 2, "triple": 3, "ट्रिपल": 3}


def _key(word: str) -> str:
    # Spellings differ in nukta and chandrabindu: अड़तीस/अडतीस, पाँच/पांच.
    return word.replace("\u093c", "").replace("\u0901", "\u0902")


_WORDS = {_key(w): str(n) for n, w in enumerate(_HINDI, start=1)}
_WORDS.update({_key(w): str(n) for w, n in _EXTRA.items()})
_WORDS.update({w: str(n) for n, w in enumerate(_ENGLISH)})
_WORDS.update({w: str(n) for w, n in _ROMAN.items()})


def digits(word: str) -> str:
    """The word as digits if it's a number word, else the word unchanged."""
    return _WORDS.get(_key(word), word)


_AMBIGUOUS = {_key(w) for w in ("दो", "एक", "do", "ek", "one")}


def _solid(word: str) -> bool:
    return _key(word) not in _AMBIGUOUS and digits(word).isdigit()


def to_digits(words: Sequence[str]) -> List[str]:
    """Number words become digits; "double 5" becomes "55"."""
    out: List[str] = []
    for i, word in enumerate(words):
        value = digits(word)
        if _key(word) in _AMBIGUOUS:
            after_number = bool(out) and (out[-1].isdigit() or out[-1] in _REPEAT)
            before_number = i + 1 < len(words) and _solid(words[i + 1])
            value = value if after_number or before_number else word
        if out and out[-1] in _REPEAT and len(value) == 1 and value.isdigit():
            out[-1] = value * _REPEAT[out[-1]]
        else:
            out.append(value)
    return out
