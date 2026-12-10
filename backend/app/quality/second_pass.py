"""
A second listen to the caller's turns.

After a recorded call, Gemini transcribes every caller turn again from the
recording, all in one request. Where it heard other numbers, or mostly other
words, the turn gets an `asr_mismatch` flag with both versions, and every
transcript flag on a turn carries Gemini's version (`second`), so a reviewer
starts the correction from it instead of typing it all.

Gemini isn't the truth either: a disagreement marks where the live
transcript most likely went wrong, and the review decides. Saaras writes
Hindi in Devanagari and English in Latin script; Gemini may write Hindi
either way, so words are compared by their consonants ("मेरा" and "mera"
are both "mr").

Gemini's transcripts are kept on the call (`asr_check`), so the flags can
be rebuilt from the turn log at any time (`all_flags`), and the reviewed
corrections score Gemini as well as the live transcripts.
"""
from __future__ import annotations

import asyncio
import base64
import json
import os
import unicodedata
from collections import Counter
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional

import httpx
import structlog

from app.config import get_app_config
from app.quality.asr_metrics import edit_distance, tokens
from app.quality.dataset import turn_window
from app.quality.flags import flag_call, make_flag
from app.quality.labels import TRANSCRIPT_FLAGS
from app.recording.clips import MODEL_RATE, encode, read_clip
from app.recording.store import recording_path
from app.recording.sync import window_to_file

logger = structlog.get_logger(__name__)

DEFAULT_MODEL = "gemini-flash-latest"  # follows the current Flash; pinned versions get retired
API_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
CLIPS_PER_REQUEST = 25
RETRY_DELAYS = (2.0, 5.0, 12.0)  # Gemini answers 429/503 under load
MISMATCH_WER = 0.5  # half the words differ
MIN_WORDS = 3  # shorter turns differ too easily ("haan ji" vs "haan")

PROMPT = (
    "Each audio clip is one turn of a caller on a phone call with a voice agent in India. Callers speak "
    "Hindi, English or a mix of both. Transcribe every clip exactly as spoken, the way a code-mixed "
    "transcript is written: Hindi words in Devanagari, English words in Latin script, numbers as digits. "
    "Don't translate, correct, summarise or add anything. If a clip has no speech, give an empty string. "
    "Return a JSON array with one string per clip, in order."
)


def api_key() -> str:
    return os.getenv("GOOGLE_API_KEY") or os.getenv("GEMINI_API_KEY") or ""


def enabled() -> bool:
    return bool(get_app_config().second_pass.get("enabled", True)) and bool(api_key())


def model_name() -> str:
    return str(get_app_config().second_pass.get("model") or DEFAULT_MODEL)


# ── Comparing across scripts ──────────────────────────────────────────────────
_DEVANAGARI = {
    "क": "k", "ख": "kh", "ग": "g", "घ": "gh", "ङ": "n", "च": "ch", "छ": "chh", "ज": "j", "झ": "jh", "ञ": "n",
    "ट": "t", "ठ": "th", "ड": "d", "ढ": "dh", "ण": "n", "त": "t", "थ": "th", "द": "d", "ध": "dh", "न": "n",
    "प": "p", "फ": "ph", "ब": "b", "भ": "bh", "म": "m", "य": "y", "र": "r", "ल": "l", "व": "v", "श": "sh",
    "ष": "sh", "स": "s", "ह": "h", "ं": "n", "ँ": "n", "ड़": "r", "ढ़": "rh", "क़": "k", "ख़": "kh", "ग़": "g",
    "ज़": "z", "फ़": "f", "य़": "y",
}
# Spellings that sound alike, folded together after vowels are dropped.
_FOLD = str.maketrans({"c": "k", "q": "k", "w": "v", "z": "j", "f": "p", "x": "k"})


def skeleton(word: str) -> str:
    """A word's consonants in Latin letters, the same in either script:
    vowels, h and a final y dropped, similar sounds folded, doubles collapsed."""
    latin = "".join(_DEVANAGARI.get(ch, ch) for ch in unicodedata.normalize("NFC", word))
    if latin.isdigit():
        return latin
    bare = "".join(ch for ch in latin if ch.isascii() and ch.isalpha() and ch not in "aeiouh").translate(_FOLD)
    bare = bare[:-1] if bare.endswith("y") else bare  # a final y is a vowel: delivery, चाय/chai
    return "".join(ch for i, ch in enumerate(bare) if i == 0 or ch != bare[i - 1])


def skeletons(text: str) -> List[str]:
    return [s for s in (skeleton(w) for w in tokens(text)) if s]


def differs(live: str, second: str) -> Optional[str]:
    """Why Gemini's transcript disagrees with the live one, or None."""
    if not tokens(second):
        return None
    said = Counter(w for w in tokens(second) if w.isdigit())
    heard = Counter(w for w in tokens(live) if w.isdigit())
    if said != heard:
        return f"Gemini heard {', '.join(said) or 'no number'} where the live transcript has {', '.join(heard) or 'none'}"
    ref = skeletons(second)
    if len(ref) >= MIN_WORDS and edit_distance(ref, skeletons(live)) / len(ref) >= MISMATCH_WER:
        return f'Gemini heard something else: "{second[:80]}"'
    return None


# ── Flags ─────────────────────────────────────────────────────────────────────
def _texts(asr_check: Optional[Dict[str, Any]]) -> Dict[str, str]:
    return (asr_check or {}).get("turns") or {}


def mismatch_flags(turn_log: Dict[str, Any], asr_check: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    texts = _texts(asr_check)
    out = []
    for turn in (turn_log or {}).get("turns") or []:
        second, live = texts.get(str(turn.get("index"))), (turn.get("text") or "").strip()
        if second is None or not live or not turn.get("speech"):
            continue  # no transcript at all is missed_speech's to flag
        why = differs(live, second)
        if why:
            span = [turn["speech"][0][0], turn["speech"][-1][1]]
            out.append(make_flag("asr_mismatch", "asr", turn, span, why, heard=live, second=second))
    return out


def all_flags(turn_log: Dict[str, Any], asr_check: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The rule flags plus the second listen's, with Gemini's version on
    every transcript flag."""
    texts = _texts(asr_check)
    flags = flag_call(turn_log) + mismatch_flags(turn_log, asr_check)
    for flag in flags:
        if flag["type"] in TRANSCRIPT_FLAGS and str(flag["turn"]) in texts:
            flag.setdefault("second", texts[str(flag["turn"])])
    return sorted(flags, key=lambda f: (f["turn"], f["type"]))


# ── Gemini ────────────────────────────────────────────────────────────────────
def _request(clips: List[bytes], keyterms: Iterable[str]) -> Dict[str, Any]:
    prompt = PROMPT
    terms = [t for t in keyterms if t.strip()]
    if terms:
        prompt += f" Words likely to come up: {', '.join(terms)}."
    parts: List[Dict[str, Any]] = [{"text": prompt}]
    for i, clip in enumerate(clips, 1):
        parts.append({"text": f"Clip {i}:"})
        parts.append({"inline_data": {"mime_type": "audio/flac", "data": base64.b64encode(clip).decode()}})
    return {
        "contents": [{"role": "user", "parts": parts}],
        "generationConfig": {
            "temperature": 0,
            "responseMimeType": "application/json",
            "responseSchema": {"type": "ARRAY", "items": {"type": "STRING"}},
            "thinkingConfig": {"thinkingBudget": 0},
        },
    }


async def _post(client: httpx.AsyncClient, model: str, key: str, body: Dict[str, Any]) -> httpx.Response:
    """POST, retrying while Gemini is overloaded or rate-limiting."""
    for delay in (*RETRY_DELAYS, None):
        response = await client.post(API_URL.format(model=model), params={"key": key}, json=body)
        if response.status_code not in (429, 500, 502, 503, 504) or delay is None:
            return response
        logger.info("second_pass.retry", status=response.status_code, wait=delay)
        await asyncio.sleep(delay)
    raise AssertionError("unreachable")


async def transcribe(clips: List[bytes], *, key: str, model: str, keyterms: Iterable[str] = (), client: Optional[httpx.AsyncClient] = None) -> List[str]:
    """One transcript per FLAC clip."""
    if not clips:
        return []
    owned = client is None
    client = client or httpx.AsyncClient(timeout=120)
    try:
        response = await _post(client, model, key, _request(clips, keyterms))
        if response.is_error:
            raise RuntimeError(f"Gemini {model} answered {response.status_code}: {response.text[:300]}")
        text = response.json()["candidates"][0]["content"]["parts"][0]["text"]
    finally:
        if owned:
            await client.aclose()
    texts = json.loads(text)
    if not isinstance(texts, list) or len(texts) != len(clips):
        raise ValueError(f"Gemini returned {len(texts) if isinstance(texts, list) else 'no list of'} transcripts for {len(clips)} clips")
    return [str(t or "").strip() for t in texts]


async def check_call(call_id: str, turn_log: Dict[str, Any], recording: Optional[Dict[str, Any]], keyterms: Iterable[str] = ()) -> Optional[Dict[str, Any]]:
    """Gemini's transcript of every caller turn: {"model", "at", "turns": {"<index>": text}}."""
    path = recording_path(call_id)
    if path is None or not path.is_file():
        return None
    sync = (recording or {}).get("sync")
    turns = [t for t in (turn_log or {}).get("turns") or [] if t.get("speech") and "index" in t]
    clips = [encode(read_clip(path, *window_to_file(turn_window(t), sync)), MODEL_RATE, "FLAC") for t in turns]
    keyterms, model, texts = list(keyterms), model_name(), []
    async with httpx.AsyncClient(timeout=120) as client:
        for i in range(0, len(clips), CLIPS_PER_REQUEST):
            texts += await transcribe(clips[i : i + CLIPS_PER_REQUEST], key=api_key(), model=model, keyterms=keyterms, client=client)
    return {
        "model": model,
        "at": datetime.now(timezone.utc).isoformat(),
        "turns": {str(t["index"]): text for t, text in zip(turns, texts)},
    }
