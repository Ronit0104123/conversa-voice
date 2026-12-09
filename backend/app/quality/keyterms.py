"""
Keyterm suggestions from reviewed calls.

When a reviewer corrects a transcript, the words they typed that the speech
service didn't hear are what it struggles with. Names and jargon among them
(product names, places, people) are what `stt.keyterms` is for: Saaras is
told they're likely to come up. Common words aren't, and numbers can't be
fixed that way, so both are left out.

A word that also appears in the agent's own text (prompt, knowledge, first
message, variables) is ranked first: it's the agent's domain.
"""
from __future__ import annotations

from collections import Counter
from typing import Any, Dict, Iterable, List

from app.agents.schema import AgentConfig
from app.quality.asr_metrics import corrections, tokens

MAX_SUGGESTIONS = 12
MAX_EXAMPLES = 3

# Words too common to be worth a keyterm, in the scripts callers use.
STOPWORDS = frozenset(
    """
    haan han haa ha nahi nahin na ji ok okay theek thik accha acha achha hello hi bye
    main mai mera meri mere hum humara aap aapka aapki aapke tum tu yeh ye woh wo vo voh
    hai hain tha thi the ho hoga hogi hoge kar karo karna karke kiya ki ka ke ko se me mein
    par pe aur ya bhi to toh hi kya kab kaise kaun kahan kyun kitna kitne kuch sab bas abhi
    bhai sir madam please thank thanks you your the and is are was were what this that for
    with have has not yes no can will just call number wala wali wale dena dijiye bataiye
    है हैं था थी थे हो का की के को से में पर और या भी तो ही क्या कब कैसे कौन कहाँ कहां
    हाँ हां हा नहीं जी मेरा मेरी मेरे मैं आप आपका आपकी आपके हम यह ये वह वो कि एक कुछ
    ठीक अच्छा बस अभी कर करो करना किया दीजिए बताइए
    """.split()
)


def _worth_it(word: str) -> bool:
    return len(word) >= 3 and not any(ch.isdigit() for ch in word) and word not in STOPWORDS


def _surface_forms(text: str) -> Dict[str, str]:
    """normalised word -> how it was written (keeps "Zivo", not "zivo")."""
    forms: Dict[str, str] = {}
    for raw in (text or "").split():
        for word in tokens(raw):
            stripped = raw.strip(".,!?;:'\"()[]")
            forms.setdefault(word, stripped if tokens(stripped) == [word] else word)
    return forms


def agent_vocabulary(config: AgentConfig) -> set:
    text = " ".join([config.system_prompt, config.knowledge, config.first_message, *config.variables.values()])
    return set(tokens(text))


def suggest(calls: Iterable[Dict[str, Any]], config: AgentConfig, limit: int = MAX_SUGGESTIONS) -> List[Dict[str, Any]]:
    """[{"term", "count", "in_prompt", "examples": [{"call_id", "turn", "said", "heard"}]}]"""
    have = {" ".join(tokens(k)) for k in config.stt.keyterms}
    vocabulary = agent_vocabulary(config)
    counts: Counter = Counter()
    forms: Dict[str, str] = {}
    examples: Dict[str, List[Dict[str, Any]]] = {}
    for case in corrections(calls):
        missed = Counter(tokens(case["said"])) - Counter(tokens(case["heard"]))
        written = _surface_forms(case["said"])
        for word in missed:
            if not _worth_it(word) or word in have:
                continue
            counts[word] += 1
            forms.setdefault(word, written.get(word, word))
            if len(examples.setdefault(word, [])) < MAX_EXAMPLES:
                examples[word].append(case)
    ranked = sorted(counts, key=lambda w: (-(w in vocabulary), -counts[w], w))
    return [
        {"term": forms[w], "count": counts[w], "in_prompt": w in vocabulary, "examples": examples[w]}
        for w in ranked[:limit]
    ]
