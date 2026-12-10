"""
How well speech recognition heard the caller, on turns a reviewer
corrected: word error rate, and entity accuracy.

Entities are what a wrong word costs most on: numbers (pin codes, phone
numbers, amounts, order ids) and the agent's keyterms (product, people and
place names). One wrong digit in a pin code breaks a delivery; three
misheard filler words don't, and WER counts them the same.

Text is compared after light normalisation, so the same words in another
form aren't counted as errors: case, punctuation, Devanagari digits
(४०० = 400), numbers written as words (बारह = 12, see numbers.py) and
digits said in groups ("400 070" = "400070").
"""
from __future__ import annotations

import unicodedata
from collections import Counter
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from app.quality.numbers import to_digits

_DEVANAGARI_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")


def tokens(text: str) -> List[str]:
    """Lower-cased words without punctuation, digit groups joined."""
    text = unicodedata.normalize("NFC", text or "").translate(_DEVANAGARI_DIGITS).lower()
    # Drop punctuation and symbols by category: a regex \w would also drop
    # Devanagari vowel signs, which are combining marks.
    text = "".join(" " if unicodedata.category(ch)[0] in "PS" else ch for ch in text)
    out: List[str] = []
    for word in to_digits(text.split()):
        if word.isdigit() and out and out[-1].isdigit():
            out[-1] += word
        else:
            out.append(word)
    return out


def edit_distance(ref: Sequence[str], hyp: Sequence[str]) -> int:
    """Word-level Levenshtein distance."""
    prev = list(range(len(hyp) + 1))
    for i, r in enumerate(ref, 1):
        cur = [i] + [0] * len(hyp)
        for j, h in enumerate(hyp, 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (r != h))
        prev = cur
    return prev[-1]


def _contains(words: Sequence[str], phrase: Sequence[str]) -> int:
    """How many times `phrase` occurs in `words`."""
    n = len(phrase)
    return sum(1 for i in range(len(words) - n + 1) if list(words[i : i + n]) == list(phrase)) if n else 0


def entities(words: Sequence[str], keyterms: Iterable[str] = ()) -> Counter:
    """The numbers and keyterms in a tokenised text, with counts."""
    found: Counter = Counter(w for w in words if w.isdigit())
    for term in keyterms:
        phrase = tokens(term)
        if phrase and not all(p.isdigit() for p in phrase):
            count = _contains(words, phrase)
            if count:
                found[" ".join(phrase)] += count
    return found


def entity_hits(reference: str, hypothesis: str, keyterms: Iterable[str] = ()) -> Tuple[int, int]:
    """(entities of the reference the hypothesis got right, entities in the reference)."""
    keyterms = list(keyterms)
    said = entities(tokens(reference), keyterms)
    heard = entities(tokens(hypothesis), keyterms)
    return sum((said & heard).values()), sum(said.values())


def score(pairs: Iterable[Tuple[str, str]], keyterms: Iterable[str] = ()) -> Dict[str, Any]:
    """WER and entity accuracy over (what was said, what was heard) pairs."""
    keyterms = list(keyterms)
    cases = errors = words = hits = total = 0
    for reference, hypothesis in pairs:
        ref = tokens(reference)
        if not ref:
            continue
        cases += 1
        errors += edit_distance(ref, tokens(hypothesis))
        words += len(ref)
        h, t = entity_hits(reference, hypothesis, keyterms)
        hits, total = hits + h, total + t
    return {
        "cases": cases,
        "words": words,
        "wer": round(errors / words, 4) if words else None,
        "entities": total,
        "entity_accuracy": round(hits / total, 4) if total else None,
    }


def corrections(calls: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Every corrected transcript label: {"call_id", "turn", "said", "heard"}."""
    out = []
    for call in calls:
        for label in call.get("labels") or []:
            if label.get("answer") == "corrected" and label.get("transcript"):
                out.append({"call_id": call.get("id"), "turn": label["turn"], "said": label["transcript"], "heard": label.get("heard") or ""})
    return out


def live_score(calls: Iterable[Dict[str, Any]], keyterms: Iterable[str] = ()) -> Dict[str, Any]:
    """The live transcripts against reviewers' corrections."""
    return score(((c["said"], c["heard"]) for c in corrections(calls)), keyterms)


def second_pass_score(calls: Iterable[Dict[str, Any]], keyterms: Iterable[str] = ()) -> Dict[str, Any]:
    """Gemini's second listen (app/quality/second_pass.py) against the same
    corrections, on the turns it transcribed."""
    calls = list(calls)
    texts = {c.get("id"): ((c.get("asr_check") or {}).get("turns") or {}) for c in calls}
    pairs = [(c["said"], texts[c["call_id"]][str(c["turn"])]) for c in corrections(calls) if str(c["turn"]) in texts.get(c["call_id"], {})]
    return score(pairs, keyterms)


def wer_between(a: str, b: str) -> Optional[float]:
    """Word error rate of `b` against `a` (None if `a` is empty)."""
    ref = tokens(a)
    return edit_distance(ref, tokens(b)) / len(ref) if ref else None
